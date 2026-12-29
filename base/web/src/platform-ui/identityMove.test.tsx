import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from './resource/httpClient'
import { createIdentityMoveClient, IdentityMovePage, PermissionProvider, type IdentityMoveClient, type MovePlan } from './index'

// "Identity import: dry run": refusals first in words, settings beside today's, the skipped who hold a moved role by
// name, the counts, and the command shown but never run. Read only: the client has one method, a GET.

const SETTINGS: MovePlan['settings'] = {
  issuer: 'https://id.example.com/idp',
  email_code: { server: true, mailer: true, company_today: true, mode_now: 'everyone', mode_after: 'everyone' },
  password_expiry_days: { server: 90, company_today: 90 },
}
const PLAN: MovePlan = {
  command: 'python -m uniops_base.identity.move_from_uniops demo people --apply --reason "<why>"',
  applied: false, settings: SETTINGS,
  create: [{ user_id: 'u1', name: 'Ava Admin', email: 'a…@x', login: 'ava@example.com' }],
  update: [{ user_id: 'u2', name: 'Ben Buyer', email: 'b…@x', login: 'ben@example.com', changes: { display_name: ['Ben', 'Ben Buyer'] } }],
  skip: [
    { user_id: 'u3', name: 'Cy NoMail', email: null, login: null, reason: 'no e-mail address', holds_moved_role: true },
    { user_id: 'u4', name: 'Di Quiet', email: null, login: null, reason: 'no e-mail address', holds_moved_role: false },
  ],
  kept: [{ user_id: 'u5', name: 'Ed Changed', email: 'e…@x', reason: 'password changed here after the move' }],
  conflicts: [{ user_id: 'u6', name: 'Flo Gone', email: 'f…@x', code: 'deactivated_here', message: 'deactivated here on 2027-01-02; identity-api has them active' }],
  refusals: [{ user_id: 'u7', name: 'Gus Twin', email: 'g…@x', code: 'shared_email', message: 'g…@x is also Hal Twin\'s address' }],
  notices: ['8 people are inactive: they are moved inactive'],
  unchanged: 12, counts: { people: 20 },
}

function wrap(ui: ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}>{ui}</PermissionProvider>
  </QueryClientProvider>)
}
const fake = (plan: Partial<MovePlan> = {}) => ({ plan: vi.fn(async () => ({ ...PLAN, ...plan })) }) satisfies IdentityMoveClient

describe('Identity import: dry run', () => {
  it('puts the refusals first, in words, before the counts and settings', async () => {
    const client = fake()
    wrap(<IdentityMovePage client={client} />)
    const stop = await screen.findByRole('region', { name: 'This would stop the move' })
    expect(stop).toHaveTextContent('This would stop the move: 1 problem to fix first')
    expect(stop).toHaveTextContent("Two people share this e-mail address: g…@x is also Hal Twin's address")
    expect(stop).toHaveTextContent('Gus Twin')
    const counts = screen.getByRole('region', { name: 'Counts' })
    // the refusal comes before the counts in the page
    expect(stop.compareDocumentPosition(counts) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    for (const [label, n] of [['To add', '1'], ['To change', '1'], ['Unchanged', '12'], ['Skipped', '2'], ['Conflicts', '1'], ['Refusals', '1'], ['people', '20']]) {
      expect(within(counts).getByText(label).parentElement).toHaveTextContent(n)
    }
    expect(client.plan).toHaveBeenCalledWith('people')
  })

  it('says nothing would stop the move when there is no refusal (admit beside the deny)', async () => {
    wrap(<IdentityMovePage client={fake({ refusals: [] })} />)
    expect(await screen.findByText('Nothing would stop the move')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'This would stop the move' })).not.toBeInTheDocument()
  })

  it('names the skipped who hold a moved role, and folds the rest', async () => {
    wrap(<IdentityMovePage client={fake()} />)
    const held = await screen.findByRole('list', { name: 'Skipped who hold a moved role' })
    expect(held).toHaveTextContent('Cy NoMail')
    expect(held).toHaveTextContent('no e-mail address')
    expect(held).not.toHaveTextContent('Di Quiet')
    expect(screen.getByText('1 skipped person holds a moved role')).toBeInTheDocument()
    expect(screen.getByText('1 other skipped')).toBeInTheDocument()
  })

  it('shows the settings beside today, and says when here is weaker', async () => {
    wrap(<IdentityMovePage client={fake()} />)
    await screen.findByText('Settings: today and here')
    expect(screen.queryByText(/Weaker than today/)).not.toBeInTheDocument()   // admit: the same as today
    expect(screen.getByText('Who is asked for a sign-in code').parentElement).toHaveTextContent('Today: EveryoneHere: Everyone')
    expect(screen.getByText('Passwords expire after').parentElement).toHaveTextContent('Today: 90 daysHere: 90 days')
  })

  it('warns when the server would ask nobody for a code or let passwords never expire', async () => {
    wrap(<IdentityMovePage client={fake({ settings: { ...SETTINGS,
      email_code: { ...SETTINGS.email_code, server: false }, password_expiry_days: { server: 0, company_today: 90 } } })} />)
    expect(await screen.findByText('Weaker than today: nobody would be asked for a sign-in code')).toBeInTheDocument()
    expect(screen.getByText('Weaker than today: passwords would never expire')).toBeInTheDocument()
    expect(screen.getByText('Who is asked for a sign-in code').parentElement).toHaveTextContent('Here: Off on this server')
  })

  it('shows the command to copy and nothing that applies', async () => {
    wrap(<IdentityMovePage client={fake()} />)
    expect(await screen.findByText(PLAN.command)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy the command' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^(apply|run|move)/i })).not.toBeInTheDocument()
  })

  it('reads the grants on their own tab', async () => {
    const client = fake()
    wrap(<IdentityMovePage client={client} />)
    await screen.findByRole('region', { name: 'This would stop the move' })
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Grants' }))
    await waitFor(() => expect(client.plan).toHaveBeenCalledWith('grants'))
  })

  it('needs both keys: with one, it says which and reads nothing', async () => {
    const client = fake()
    wrap(<IdentityMovePage client={client} />, (k) => k === 'identity.users.manage')
    expect(await screen.findByText('You cannot see this report')).toBeInTheDocument()
    expect(client.plan).not.toHaveBeenCalled()
  })

  it('says calmly that no source is configured (the 409, as the server sends it), with no Retry', async () => {
    const body = { error: { code: 'move.no_source', message: 'no source configured' } }
    const client = { plan: vi.fn(async () => { throw new ApiError('no source configured', 409, undefined, body) }) }
    wrap(<IdentityMovePage client={client} />)
    const note = await screen.findByRole('region', { name: 'No source' })
    expect(note).toHaveTextContent('No source is configured')
    expect(note).toHaveTextContent('This server has nothing to move from')
    expect(screen.queryByRole('button', { name: /try again|retry/i })).not.toBeInTheDocument()
    expect(screen.queryByText('Settings: today and here')).not.toBeInTheDocument()
  })

  it('another 409 is an error with its words and Retry (deny beside the calm note)', async () => {
    const body = { error: { code: 'move.refused', message: 'the source is being written' } }
    const client = { plan: vi.fn(async () => { throw new ApiError('the source is being written', 409, undefined, body) }) }
    wrap(<IdentityMovePage client={client} />)
    expect(await screen.findByText(/the source is being written/)).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'No source' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /try again|retry/i })).toBeInTheDocument()
  })

  it('reads the grants as keys given to roles and roles given to people, and names the skipped holders', async () => {
    const grants: Partial<MovePlan> = {
      create: [{ role: 'shop_finance', key: 'shop.settle' }, { role: 'shop_finance', key: null, user_id: 'u8', name: 'Ivy Payer', email: 'i…@x' }],
      update: [],
      skip: [{ role: 'shop_viewer', key: null, user_id: 'u9', name: 'Jon NoMail', email: null, reason: 'the person is not moved: no e-mail address' }],
      kept: [{ role: 'admin', key: 'identity.users.manage', reason: 'the base gives it and the source does not' }],
      conflicts: [], refusals: [{ code: 'starting_set_mismatch', message: "the Administrator's keys differ from its starting set", role: 'admin', key: null }],
    }
    const client = { plan: vi.fn(async (part: string) => ({ ...PLAN, ...(part === 'grants' ? grants : {}) })) }
    wrap(<IdentityMovePage client={client} />)
    await screen.findByRole('region', { name: 'This would stop the move' })
    fireEvent.mouseDown(screen.getByRole('tab', { name: 'Grants' }))
    expect(await screen.findByRole('list', { name: 'Keys to give roles' })).toHaveTextContent('shop_finance → shop.settle')
    const people = screen.getByRole('list', { name: 'Roles to give people' })
    expect(people).toHaveTextContent('shop_finance → Ivy Payer · i…@x')
    expect(people).not.toHaveTextContent('shop.settle')                         // a key row is not a person's
    expect(screen.getByRole('list', { name: 'Skipped who hold a moved role' })).toHaveTextContent('Jon NoMail')
    expect(screen.getByRole('list', { name: 'Kept as they are' })).toHaveTextContent('the base gives it and the source does not')
    expect(screen.queryByText(/^To change \(/)).not.toBeInTheDocument()            // always empty for grants: no section (the count stays)
    expect(screen.getByRole('list', { name: 'Refusals' })).toHaveTextContent('Role admin')
  })

  it('shows an issue that names nobody by its words and keys, with no empty name line', async () => {
    wrap(<IdentityMovePage client={fake({ refusals: [
      { code: 'no_manager', message: 'after the move nobody active with an address could manage roles', keys: ['identity.roles.manage'] },
      { code: 'no_admin_role', message: 'there is no Administrator role here' },
      { code: 'retired_here', message: 'Clerk is retired here', role: 'clerk', key: null },
    ] })} />)
    const list = await screen.findByRole('list', { name: 'Refusals' })
    const items = within(list).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('Nobody would be left to manage people and roles: after the move nobody active')
    expect(items[0]).toHaveTextContent('Keys: identity.roles.manage')
    expect(items[0]).not.toHaveTextContent('—')
    expect(items[1]).toHaveTextContent('There is no Administrator role here: there is no Administrator role here')
    expect(items[2]).toHaveTextContent('The role is retired here: it is not given back: Clerk is retired here')
  })

  it("shows the password kept in the base with the server's reason", async () => {
    wrap(<IdentityMovePage client={fake({ kept: [
      { user_id: 'u5', name: 'Ed Changed', email: 'e…@x', reason: 'password kept: changed in the base' },
      { user_id: 'u6', name: 'Fay Old', email: 'f…@x', reason: 'password kept: the source has no change date' },
    ] })} />)
    const kept = await screen.findByRole('list', { name: 'Kept as they are' })
    expect(kept).toHaveTextContent('Ed Changed · e…@xpassword kept: changed in the base')
    expect(kept).toHaveTextContent('password kept: the source has no change date')
  })

  it("says the server's words when the command refuses the run (409 move.refused)", async () => {
    const client = { plan: vi.fn(async () => { throw new ApiError('the source is being written: try again in a minute', 409, { code: 'move.refused', message: 'the source is being written: try again in a minute' }) }) }
    wrap(<IdentityMovePage client={client} />)
    expect(await screen.findByText(/the source is being written: try again in a minute/)).toBeInTheDocument()
  })

  it('reads one GET per part, from the path the server serves', async () => {
    const get = vi.fn(async () => PLAN)
    const client = createIdentityMoveClient({ get, post: vi.fn(), put: vi.fn() } as never)
    await client.plan('people')
    await client.plan('grants')
    expect(get.mock.calls).toEqual([['/identity/move-from-uniops/people/plan'], ['/identity/move-from-uniops/grants/plan']])
  })
})
