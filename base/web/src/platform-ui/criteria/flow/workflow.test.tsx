import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { PermissionProvider } from '../../patterns/PermissionGate'
import type { WorkflowMeta } from '../../resource/listMeta'
import type { ActionOut, ActionRunBody, AuditEntry, OpenTransition } from '../../resource/ResourceClient'
import { RecordStatus, StateBadge } from './RecordStatus'
import { stepActions } from './stepActions'
import { timeInState } from './timeInState'
import { RecordActionDialog } from '../../patterns/RecordActionDialog'
import { RecordSheetHostContext } from '../../patterns/recordSheetHost'
import { SelectionBar } from '../../patterns/SelectionBar'
import { StatusHistory, statusSteps } from './StatusHistory'
import { WorkflowOverview } from './WorkflowOverview'

// components.md §4, slice 6: a record's state and next steps (RecordStatus), its way through the workflow
// (StatusHistory), and the workflow for its administrators (WorkflowOverview). The server decides; these say it.

const parts = (verb: string, from: string[], reason: 'none' | 'optional' | 'required' = 'none') =>
  ({ verb, one: 'contact', many: 'contacts', from, criteria: null, reason, then: [], system: false })
const FLOW: WorkflowMeta = {
  name: 'contact', field: 'status',
  states: [
    { key: 'lead', label: 'Lead', tone: 'info', help: 'Not yet a customer.', final: false, flags: [] },
    { key: 'active', label: 'Active', tone: 'success', help: '', final: false, flags: [] },
    { key: 'archived', label: 'Archived', tone: 'neutral', help: 'Kept for the record.', final: true, flags: [] },
  ],
  transitions: [
    { id: 'activate', label: 'Activate', from: ['lead'], to: 'active', key: 'contacts.manage', reason: 'none', confirm: null,
      sends: null, system: false, parts: parts('activate', ['Lead']) },
    { id: 'archive', label: 'Archive', from: ['lead', 'active'], to: 'archived', key: 'contacts.manage', reason: 'required',
      confirm: 'It leaves the lists.', sends: null, system: false, parts: parts('archive', ['Lead', 'Active'], 'required') },
  ],
}
type Contact = { id: number; version: number; name: string; status: string }
const ADA: Contact = { id: 7, version: 3, name: 'Ada', status: 'lead' }

function wrap(children: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><PermissionProvider can={() => true}>{children}</PermissionProvider></QueryClientProvider>)
}

function host() {
  const run = vi.fn(async (_id: string, body: ActionRunBody): Promise<ActionOut> => ({
    action: _id, dry_run: !!body.dry_run, results: [{ id: 7, status: 'done' }], counts: { done: 1, skipped: 0, failed: 0 },
  }))
  return { run, name: (c: Contact) => c.name }
}

describe('RecordStatus', () => {
  const OPEN: OpenTransition[] = [
    { id: 'activate', label: 'Activate', to: 'active', reason: 'none', allowed: true, why_not: null },
    { id: 'archive', label: 'Archive', to: 'archived', reason: 'required', allowed: false,
      why_not: 'You may not archive this contact: it is outside the contacts you may change.' },
  ]

  it('the state as a badge with its help; an open transition is a button with its sentence; a closed one is greyed with why', async () => {
    wrap(<RecordStatus workflow={FLOW} state="lead" transitions={OPEN} record={ADA} host={host()} who={{ activate: ['Contacts editor'] }} />)
    const status = document.querySelector('[data-record-status]') as HTMLElement
    expect(within(status).getByText('Lead')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'About Lead' }))
    expect(await screen.findByText('Not yet a customer.')).toBeInTheDocument()
    const bar = screen.getByRole('toolbar', { name: 'Next steps' })
    expect(within(bar).getByRole('button', { name: 'Activate' })).toHaveAttribute('title',
      'Contacts editor can activate a contact while it is Lead.')
    expect(within(bar).queryByRole('button', { name: 'Archive' })).toBeNull()            // not offered as a button
    fireEvent.keyDown(within(bar).getByRole('button', { name: 'More actions' }), { key: 'Enter' })
    const item = await screen.findByRole('menuitem', { name: /Archive/ })
    expect(item).toHaveAttribute('aria-disabled', 'true')
    expect(item).toHaveTextContent('outside the contacts you may change')
  })

  it('running one: the server\'s dry run, then the run; a required reason is asked for and sent', async () => {
    const h = host()
    const onDone = vi.fn()
    const open = OPEN.map((o) => ({ ...o, allowed: true, why_not: null }))
    wrap(<RecordStatus workflow={FLOW} state="lead" transitions={open} record={ADA} host={h} onDone={onDone} />)
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Archive: Ada')).toBeInTheDocument()
    expect(within(dialog).getByText('It leaves the lists.')).toBeInTheDocument()
    expect(await within(dialog).findByText('It will be Archived.')).toBeInTheDocument()
    expect(h.run).toHaveBeenCalledWith('archive', { ids: { 7: 3 }, dry_run: true })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }))
    await new Promise((r) => setTimeout(r, 50))
    expect(h.run).toHaveBeenCalledTimes(1)                                    // required: refused empty, nothing sent
    fireEvent.change(within(dialog).getByLabelText(/Reason \(required\)/), { target: { value: 'moved abroad' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(h.run).toHaveBeenLastCalledWith('archive', { ids: { 7: 3 }, reason: 'moved abroad', input: { reason: 'moved abroad' } }))
    await waitFor(() => expect(onDone).toHaveBeenCalled())
  })

  it('with no holders given a step says what you can do, never that no role can', () => {
    wrap(<RecordStatus workflow={FLOW} state="lead" transitions={OPEN} record={ADA} host={host()} />)
    expect(screen.getByRole('button', { name: 'Activate' })).toHaveAttribute('title', 'You can activate a contact while it is Lead.')
  })

  it('an optional reason may be left empty, and then none is sent', async () => {
    const h = host()
    const flow: WorkflowMeta = { ...FLOW, transitions: FLOW.transitions.map((t) => (t.id === 'activate' ? { ...t, reason: 'optional' as const } : t)) }
    wrap(<RecordStatus workflow={flow} state="lead" record={ADA} host={h}
      transitions={[{ id: 'activate', label: 'Activate', to: 'active', reason: 'optional', allowed: true, why_not: null }]} />)
    fireEvent.click(screen.getByRole('button', { name: 'Activate' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Activate' }))
    await waitFor(() => expect(h.run).toHaveBeenCalledTimes(2))
    const [, body] = h.run.mock.calls[1]
    expect(body.ids).toEqual({ 7: 3 })
    expect('reason' in body).toBe(false)                                       // left empty: no reason sent
  })
})

describe('RecordStatus reads the record again', () => {
  // the page's own read of the record: its state and version as they are on the server now
  let server: { state: string; version: number }
  let reads = 0
  const refused = Object.assign(new Error('x'), { status: 409, body: { error: { code: 'workflow.moved',
    message: 'Someone else changed this record: it is now Archived.' } } })
  function Page({ run, step = 'activate' }: { run: (body: ActionRunBody) => Promise<ActionOut>; step?: string }) {
    const q = useQuery({ queryKey: ['rec'], queryFn: async () => { reads += 1; return { ...server } } })
    if (!q.data) return null
    const open = FLOW.transitions.filter((t) => t.from.includes(q.data.state) && t.id === step)
      .map((t) => ({ id: t.id, label: t.label, to: t.to, reason: t.reason, allowed: true, why_not: null }))
    return <RecordStatus workflow={FLOW} state={q.data.state} transitions={open} record={{ ...ADA, version: q.data.version }}
      host={{ name: (c: Contact) => c.name, run: (_id, body) => run(body) }} />
  }
  const ok = (body: ActionRunBody): ActionOut => ({ action: 'activate', dry_run: !!body.dry_run, results: [{ id: 7, status: 'done' }],
    counts: { done: 1, skipped: 0, failed: 0 } })
  const press = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Activate' }))
    fireEvent.click(await within(await screen.findByRole('dialog')).findByRole('button', { name: 'Activate' }))
  }
  const badge = () => (document.querySelector('[data-record-status]') as HTMLElement).textContent

  it('after a step it shows the new state', async () => {
    server = { state: 'lead', version: 3 }
    wrap(<Page run={async (b) => { if (!b.dry_run) server = { state: 'active', version: 4 }; return ok(b) }} />)
    await press()
    await waitFor(() => expect(badge()).toContain('Active'))
    // its button is gone: the keyboard is at the status, not lost to the page
    await waitFor(() => expect(document.activeElement).toBe(document.querySelector('[data-record-status]')))
  })

  it('someone else was first: said in words, and the state is theirs', async () => {
    server = { state: 'lead', version: 3 }
    wrap(<Page run={async (b) => { if (b.dry_run) return ok(b); server = { state: 'archived', version: 4 }; throw refused }} />)
    await press()
    expect(await screen.findByText('Someone else changed this record: it is now Archived.')).toBeInTheDocument()
    await waitFor(() => expect(badge()).toContain('Archived'))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).queryByRole('button', { name: 'Activate' })).toBeNull()   // it cannot run any more: only Close
    expect(dialog.querySelector('form')).toBeNull()
  })

  it('someone else was first, seen by the dry run: only the reason and Close, and the state is theirs', async () => {
    server = { state: 'lead', version: 3 }
    const moved = 'Someone else changed this record: it is now Archived.'
    const run = vi.fn(async (b: ActionRunBody): Promise<ActionOut> => {
      server = { state: 'archived', version: 4 }
      return { action: 'activate', dry_run: !!b.dry_run, counts: { done: 0, skipped: 0, failed: 1 },
        results: [{ id: 7, status: 'failed', reason: moved, code: 'workflow.moved' }] }
    })
    wrap(<Page run={run} />)
    const step = await screen.findByRole('button', { name: 'Activate' })
    step.focus()
    fireEvent.click(step)
    const dialog = await screen.findByRole('dialog')
    expect(await within(dialog).findByRole('alert')).toHaveTextContent(moved)
    expect(dialog.querySelector('[data-action-preview]')!.textContent).toBe(moved)    // nothing else: no count, no name
    expect(within(dialog).queryByRole('button', { name: 'Activate' })).toBeNull()
    await waitFor(() => expect(badge()).toContain('Archived'))                          // behind the dialog, already
    fireEvent.click(within(within(dialog).getByRole('group', { name: 'Form actions' })).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(run).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(document.activeElement).toBe(document.querySelector('[data-record-status]')))
  })

  it('someone changed another field while it was open: said, what was typed stays, the next press sends the new version', async () => {
    server = { state: 'lead', version: 3 }
    const sent: ActionRunBody[] = []
    const run = async (b: ActionRunBody): Promise<ActionOut> => {
      if (b.dry_run) return ok(b)
      sent.push(b)
      if (sent.length > 1) return ok(b)
      server = { state: 'lead', version: 4 }
      return { action: 'activate', dry_run: false, counts: { done: 0, skipped: 0, failed: 1 },
        results: [{ id: 7, status: 'failed', reason: 'changed since you selected it: reload and look again', code: 'entity.stale' }] }
    }
    wrap(<Page run={run} step="archive" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Archive' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.change(await within(dialog).findByLabelText(/Reason/), { target: { value: 'moved abroad' } })
    const before = reads
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }))
    expect(await within(dialog).findByText('Someone else changed this record. Look at it as it is now, then try again.')).toBeInTheDocument()
    await waitFor(() => expect(reads).toBe(before + 1))
    expect(within(dialog).getByLabelText(/Reason/)).toHaveValue('moved abroad')
    await waitFor(() => expect(within(dialog).getByRole('button', { name: 'Archive' })).toBeEnabled())
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(sent).toHaveLength(2))
    expect(sent.map((b) => [b.ids, b.reason])).toEqual([[{ 7: 3 }, 'moved abroad'], [{ 7: 4 }, 'moved abroad']])
  })
})

describe('StateBadge', () => {
  it('a state in its words; one the workflow does not know, or before it is read, as it is', () => {
    wrap(<><StateBadge workflow={FLOW} state="lead" /><StateBadge workflow={FLOW} state="gone" /><StateBadge workflow={undefined} state="active" /></>)
    for (const t of ['Lead', 'gone', 'active']) expect(screen.getByText(t)).toBeInTheDocument()
  })
})

describe('StatusHistory', () => {
  const E = (id: number, action: AuditEntry['action'], before: string | null, after: string | null, reason: string | null,
    extra: Record<string, unknown> = {}): AuditEntry => ({
    id, at: '2026-12-18T15:00:00Z', user_name: 'Dana Clarke', action, reason,
    before: before === null ? null : { status: before }, after: after === null ? { ...extra } : { status: after, ...extra },
  })
  const ENTRIES = [
    E(4, 'update', 'active', 'archived', 'Archive: moved abroad'),
    E(3, 'update', null, null, null, { name: 'Ada L.' }),                    // an edit of another field: not a step
    E(2, 'update', 'lead', 'active', 'Activate'),
    E(1, 'create', null, 'lead', null),
  ]

  it('says each move in words, newest first; an edit of another field is not a step', () => {
    expect(statusSteps(FLOW, ENTRIES).map((s) => [s.label, s.from, s.to, s.reason])).toEqual([
      ['Archive', 'active', 'archived', 'moved abroad'], ['Activate', 'lead', 'active', null], ['Created', null, 'lead', null]])
    wrap(<StatusHistory workflow={FLOW} entries={ENTRIES} />)
    const list = screen.getByRole('list', { name: 'Status history' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(3)
    expect(items[0]).toHaveTextContent('Archive, by Dana Clarke')
    expect(items[0]).toHaveTextContent('Active → Archived · moved abroad')
    expect(items[2]).toHaveTextContent('Created, by Dana Clarke')
    expect(items[2]).toHaveTextContent('as Lead')
  })

  it('a change the workflow did not make (an import) is "Changed", with whatever reason it had; none at all says so', () => {
    expect(statusSteps(FLOW, [E(9, 'update', 'lead', 'archived', 'import of 18 Dec')])[0])
      .toMatchObject({ label: 'Changed', transition: null, reason: 'import of 18 Dec' })
    wrap(<StatusHistory workflow={FLOW} entries={[]} />)
    expect(screen.getByText('No status changes yet.')).toBeInTheDocument()
  })
})

describe('WorkflowOverview', () => {
  it('the diagram beside the list; choosing a transition says its sentence, key and confirm; a state its help and ways out', () => {
    wrap(<WorkflowOverview workflow={FLOW} who={{ archive: ['Contacts editor', 'Manager', 'Clerk'] }}
      keyLabel={(k) => (k === 'contacts.manage' ? 'Manage contacts' : k)} label="Contact workflow" />)
    const list = screen.getByRole('list', { name: 'Contact workflow' })
    const detail = document.querySelector('[data-workflow-detail]') as HTMLElement
    expect(detail).toHaveTextContent('Choose a state or a transition')
    fireEvent.click(within(list).getAllByRole('button', { name: /^Archive/ })[0])
    expect(detail).toHaveTextContent('Contacts editor, Manager and 1 more can archive a contact while it is Lead or Active; a reason is required.')
    expect(detail).toHaveTextContent('Needs the permission “Manage contacts”')
    expect(detail).toHaveTextContent('which records: the role’s Edit cell (Data access).')
    expect(detail).toHaveTextContent('Held by: Contacts editor, Manager, Clerk.')
    expect(detail).toHaveTextContent('Asks to confirm: It leaves the lists.')
    fireEvent.click(within(list).getByRole('button', { name: 'Lead' }))
    expect(detail).toHaveTextContent('Lead · where a record starts')
    expect(detail).toHaveTextContent('Not yet a customer.')
    expect(detail).toHaveTextContent('Ways out: Activate → Active, Archive → Archived.')
  })

  it('a transition with criteria of its own says where they are', () => {
    const flow = { ...FLOW, transitions: FLOW.transitions.map((t) => ({ ...t, condition: t.id === 'archive' })) }
    wrap(<WorkflowOverview workflow={flow} label="Contact workflow" />)
    fireEvent.click(within(screen.getByRole('list', { name: 'Contact workflow' })).getAllByRole('button', { name: /^Archive/ })[0])
    expect(document.querySelector('[data-workflow-detail]')).toHaveTextContent('which records: the role’s Archive line, inside its Edit cell (Data access).')
  })
})

// Slice 3 (round 2): the steps on a list's selection.
describe('stepActions on a selection', () => {
  const BOB: Contact = { id: 8, version: 1, name: 'Bob', status: 'active' }, CY: Contact = { id: 9, version: 4, name: 'Cy', status: 'lead' }
  const bar = (rows: Contact[], run = vi.fn(), target?: { query: string; expected: number }, can: (k: string) => boolean = () => true) => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(<QueryClientProvider client={qc}><PermissionProvider can={can}>
      <SelectionBar count={target?.expected ?? rows.length} rows={rows} target={target ?? { rows }} onClear={() => {}} actions={stepActions<Contact>(FLOW)}
        host={{ run, name: (c: Contact) => c.name }} /></PermissionProvider></QueryClientProvider>)
    return run
  }
  it('offers the steps open to at least one, with how many; one that fits nobody is not there', () => {
    bar([ADA, BOB, CY])
    expect(screen.getByRole('button', { name: 'Activate (up to 2)' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Archive (up to 3)' })).toBeInTheDocument()
  })
  it('only an Active one chosen: Activate is not offered', () => {
    bar([BOB])
    expect(screen.queryByRole('button', { name: /^Activate/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'Archive (up to 1)' })).toBeInTheDocument()
  })
  it('an action that fits none of them is greyed with 0, never "up to 0"; all matching: no number', () => {
    const acts = [{ ...stepActions<Contact>(FLOW)[0], whenNotFit: 'greyed' as const }]
    const show = (target: { rows: Contact[] } | { query: string; expected: number }) => wrap(<SelectionBar count={1} rows={[BOB]} target={target} onClear={() => {}} actions={acts} host={{ run: vi.fn(), name: (c: Contact) => c.name }} />)
    const some = show({ rows: [BOB] })
    expect(screen.getByRole('button', { name: 'Activate (0)' })).toHaveAttribute('aria-disabled', 'true')
    some.unmount()
    show({ query: 'x', expected: 1 })
    expect(screen.getByRole('button', { name: 'Activate' })).toBeInTheDocument()
  })
  it('all matching: every step is offered, for the server to judge; it goes as the query', async () => {
    const run = bar([BOB], vi.fn(async () => ({ action: 'activate', dry_run: true, results: [], counts: { done: 0, skipped: 0, failed: 0 } })), { query: 'search=x', expected: 40 })
    fireEvent.click(screen.getByRole('button', { name: 'Activate' }))
    await waitFor(() => expect(run).toHaveBeenCalledWith('activate', { query: 'search=x', expected: 40, dry_run: true }))
  })
  it('one outside the criteria is named with why, and only the others are sent, with the reason', async () => {
    const why = 'You may not archive this contact: it is outside the contacts you may archive.'
    const run = bar([ADA, BOB, CY], vi.fn(async (id: string, b: ActionRunBody): Promise<ActionOut> => {
      const results = Object.keys(b.ids ?? {}).map((k) => (k === '8' ? { id: 8, status: 'skipped' as const, reason: why } : { id: Number(k), status: 'done' as const }))
      return { action: id, dry_run: !!b.dry_run, results, counts: { done: results.filter((r) => r.status === 'done').length, skipped: results.filter((r) => r.status === 'skipped').length, failed: 0 } }
    }))
    fireEvent.click(screen.getByRole('button', { name: 'Archive (up to 3)' }))
    const dialog = await screen.findByRole('dialog', { name: 'Archive: 3 contacts' })
    expect(await within(dialog).findByText('2 contacts will be Archived.')).toBeInTheDocument()
    expect(within(dialog).getByText('1 is left out:')).toBeInTheDocument()
    expect(within(dialog).getByText(`Bob: ${why}`)).toBeInTheDocument()
    fireEvent.change(within(dialog).getByRole('textbox', { name: /Reason/ }), { target: { value: 'gone away' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Archive (2)' }))
    await waitFor(() => expect(run).toHaveBeenCalledTimes(2))
    expect(run.mock.calls[1]).toEqual(['archive', { ids: { 7: 3, 9: 4 }, reason: 'gone away', input: { reason: 'gone away' } }])
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})

// Slice 4 (round 2): how long in this state, and a step that takes the record out of one's own sight.
describe('timeInState', () => {
  const now = new Date(2026, 11, 21, 12).getTime(), at = (day: number, hour = 9) => new Date(2026, 11, day, hour).toISOString()
  const row = (id: number, day: number, more: Partial<AuditEntry>): AuditEntry => ({ id, at: at(day), user_name: 'Dana', action: 'update', before: null, after: null, reason: null, ...more })
  const made = row(1, 1, { action: 'create', after: { status: 'lead' } })
  const moved = row(2, 9, { before: { status: 'lead' }, after: { status: 'active' }, reason: 'Activate' })
  const edit = row(3, 15, { before: { city: 'A' }, after: { city: 'B' } })
  it('from the last move into it, never from a later edit; whole days', () => {
    expect(timeInState(FLOW, 'active', [edit, moved, made], now)?.words).toBe('for 12 days')
    expect(timeInState(FLOW, 'lead', [made], now)?.words).toBe('for 20 days')
    expect(timeInState(FLOW, 'active', [{ ...moved, at: at(20, 23) }, made], now)?.words).toBe('for 1 day')
    expect(timeInState(FLOW, 'active', [{ ...moved, at: at(21) }, made], now)?.words).toBe('since today')
  })
  it('a history that does not hold the move says only what is sure, or that it is not known', () => {
    expect(timeInState(FLOW, 'active', [edit], now)?.words).toBe('for at least 6 days')
    expect(timeInState(FLOW, 'active', [], now)).toBeNull()
    expect(timeInState(FLOW, 'archived', [moved, made], now)).toBeNull()  // it ends elsewhere
    expect(timeInState(FLOW, 'active', [{ ...edit, withheld: 1 }], now)).toBeNull()  // the hidden change may be it
  })
  it('reads as part of the status; not known, it is only in the help; not given, nothing is said', async () => {
    const show = (entries?: AuditEntry[]) => wrap(<RecordStatus workflow={FLOW} state="lead" transitions={[]} record={ADA} host={host()} entries={entries} />)
    const today = show([{ ...made, at: new Date().toISOString() }])
    expect(document.querySelector('[data-record-status]')).toHaveTextContent('Leadsince today')  // the badge, then the time
    today.unmount()
    const unknown = show([])
    expect(document.querySelector('[data-time-in-state]')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'About Lead' }))
    expect(await screen.findByText('Since when is not recorded.')).toBeInTheDocument()
    unknown.unmount()
    show()
    expect(document.querySelector('[data-time-in-state]')).toBeNull()
    const about = screen.queryByRole('button', { name: 'About Lead' })
    if (about) fireEvent.click(about)
    expect(screen.queryByText('Since when is not recorded.')).toBeNull()
  })
})

describe('a step that takes the record out of sight', () => {
  const ACT = stepActions<Contact>(FLOW)[0], BOB: Contact = { id: 8, version: 1, name: 'Bob', status: 'lead' }
  const run = (gone: number[]) => vi.fn(async (id: string, b: ActionRunBody): Promise<ActionOut> => {
    const results = Object.keys(b.ids ?? {}).map((k) => ({ id: Number(k), status: 'done' as const, leaves_sight: gone.includes(Number(k)) }))
    return { action: id, dry_run: !!b.dry_run, results, counts: { done: results.length, skipped: 0, failed: 0 } }
  })
  const show = (rows: Contact[], gone: number[], one = false, close = vi.fn(), say = vi.fn()) => {
    wrap(<RecordSheetHostContext.Provider value={{ open: true, close, say } as never}>
      <RecordActionDialog one={one} open onOpenChange={() => {}} action={ACT} target={{ rows }} host={{ run: run(gone), name: (c: Contact) => c.name }} /></RecordSheetHostContext.Provider>)
    return { close, say }
  }
  it('of many: how many and which; none: no such line', async () => {
    show([ADA, BOB], [8])
    expect(await screen.findByText('After this you will no longer see 1 of them: Bob.')).toBeInTheDocument()
  })
  it('of many, none leaves: no such line', async () => {
    show([ADA, BOB], [])
    expect(await screen.findByText('2 contacts will be Active.')).toBeInTheDocument()
    expect(screen.queryByText(/no longer see/)).toBeNull()
  })
  it('of one, from its own sheet: said before, and the sheet closes after; one that stays keeps it open', async () => {
    const { close, say } = show([ADA], [7], true)
    expect(await screen.findByText('After this you will no longer see Ada.')).toBeInTheDocument()
    expect(close).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Activate' }))
    await waitFor(() => expect(close).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(say).toHaveBeenCalledWith(expect.objectContaining({ text: expect.stringMatching(/^You no longer see Ada\. .*now Active$/) })))
  })
  it('the sheet is gone before the screen is read again, and the list speaks after that read', async () => {
    const order: string[] = []
    const Reads = ({ what }: { what: string }) => { useQuery({ queryKey: [what], queryFn: async () => { await new Promise((ok) => setTimeout(ok, 20)); order.push(what); return 1 } }); return null }
    function Page() {
      const [open, setOpen] = useState(true)
      return (
        <>
          <Reads what="list" />
          {open && (
            <RecordSheetHostContext.Provider value={{ open, close: () => setOpen(false), say: () => order.push('said') } as never}>
              <Reads what="sheet" />
              <RecordActionDialog one open onOpenChange={() => {}} action={ACT} target={{ rows: [ADA] }} host={{ run: run([7]), name: (c: Contact) => c.name }} />
            </RecordSheetHostContext.Provider>
          )}
        </>
      )
    }
    wrap(<Page />)
    await waitFor(() => expect(order).toEqual(['list', 'sheet']))
    fireEvent.click(await screen.findByRole('button', { name: 'Activate' }))
    await waitFor(() => expect(order).toContain('said'))
    expect(order).toEqual(['list', 'sheet', 'list', 'said'])
  })
  it('of one that stays in sight the sheet stays', async () => {
    const { close } = show([ADA], [], true)
    const button = await screen.findByRole('button', { name: 'Activate' })
    fireEvent.click(button)
    await waitFor(() => expect(button).not.toBeDisabled())
    await new Promise((r) => setTimeout(r, 30))
    expect(close).not.toHaveBeenCalled()
  })
})
