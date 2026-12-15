import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { Sheet } from './primitives/Sheet'
import { ChangeBar, CrudPage, NoticeScope, PermissionProvider, ViewsProvider, type AccessRead, type ColumnDef, type FieldSpec, type IdentityClient } from './index'
import type { ResourceClient } from './resource/ResourceClient'
import { SidePanel } from './primitives/SidePanel'
import { AccessScreen } from './identity/AccessScreen'
import { RoleAccessTab } from './identity/RoleAccessTab'
import { previewWords } from './identity/ScopePanel'
import { keyIndex } from './identity/accessModel'
import { chooseMoreAction, openMoreActions } from './testing'

// UX round 2 (role-management-ux.md §7): a linked key names every entity and verb it ticks (H1), an action's preview
// is counted inside the holder's View (H2), a record says up front that it is read-only and why (H3) and shows its
// values as text (H4), the Security & system group never bulk-gives (M1), Escape closes the innermost layer (M2), the
// matrix's icons explain themselves on hover, focus and tap (M3), the change bar docks at the sheet's bottom (M6) and
// Advanced: all keys goes through it (M8).

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}
const key = (k: string, label: string, given: boolean, extra: object = {}) => ({ key: k, key_label: label, given, parent: null, lock: null, ...extra })
const MANAGE = key('contacts.manage', 'Add and change contacts', true)
const VIEW = key('contacts.read', 'View contacts', true)
const ent = (rt: string, label: string) => ({ record_type: rt, label, children: [], scope: null, cells: {
  view: VIEW, create: MANAGE, edit: MANAGE, delete: MANAGE } })

function read(): AccessRead {
  return {
    owner: 'role', owner_id: 3, owner_label: 'Contacts editor', owner_key: 'contacts_editor', owner_active: true, version: 1,
    zone: null, is_default: false, system: false, zones: [], locks: { keys: null, zone: null, default: null }, scopes_shown: false, unknown: [],
    modules: [
      { name: 'contacts', label: 'Contacts', system: false, more: [],
        entities: [ent('contacts.company', 'Company'), ent('contacts.contact', 'Contact'), ent('contacts.region', 'Region')] },
      { name: 'identity', label: 'Users and roles', system: true, entities: [], more: [
        { ...key('identity.users.read', 'View users', false), depth: 0 },
        { ...key('identity.roles.manage', 'Manage roles', false), depth: 0 },
      ] },
    ],
  } as unknown as AccessRead
}
function client(r = read()) {
  return {
    access: vi.fn(async () => r), dataRuleTypes: vi.fn(async () => []), holders: vi.fn(async () => []),
    changeRoleAccess: vi.fn(async () => r), network: vi.fn(async () => ({ zones: [] })),
    permissionTree: vi.fn(async () => [{ name: 'identity', label: 'Users and roles', permissions: [
      { key: 'identity.users.read', label: 'View users', held: true, parent: null, children: [] },
      { key: 'identity.roles.manage', label: 'Manage roles', held: true, parent: null, children: [] }] }]),
  } as unknown as IdentityClient
}
const cell = (name: RegExp) => screen.getByRole('gridcell', { name })
const press = (el: HTMLElement, k: string) => { act(() => el.focus()); fireEvent.keyDown(el, { key: k }) }
const bar = () => screen.getByRole('region', { name: 'Unsaved changes' })

describe('UX round 2: the role screen', () => {
  it('H1: one key over three entities names them all, with its box count, in the bar, the review and the cell', async () => {
    const idx = keyIndex(read())
    expect(idx.get('contacts.manage')!.where).toBe('Company, Contact, Region › Create · Edit · Delete (9 boxes)')
    expect(idx.get('identity.users.read')!.where).toBe('Users and roles')   // a key of its own: no count
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    press(cell(/^Region, Delete/), ' ')
    const words = 'Company, Contact, Region › Create · Edit · Delete (9 boxes): take away “Add and change contacts”'
    expect(bar()).toHaveTextContent(words)
    expect(cell(/^Company, Create: not given/)).toBeInTheDocument()       // the bar says what one click did
    fireEvent.click(within(bar()).getByRole('button', { name: 'Review changes' }))
    expect(await screen.findByRole('dialog', { name: 'Review changes' })).toHaveTextContent(words)
  })

  it('M3: a link icon says which boxes it ties, on a tap (not a title)', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    const link = within(cell(/^Contact, Edit/)).getByRole('button', { name: 'Linked boxes' })
    expect(link).not.toHaveAttribute('title')
    fireEvent.click(link)
    await waitFor(() => expect(document.querySelector('[data-help-content]'))
      .toHaveTextContent(/One permission, “Add and change contacts”: Company, Contact, Region › Create · Edit · Delete \(9 boxes\)/))
  })

  it('M1: the Security & system group never gives its keys at once (deny); each key one by one does (admit)', async () => {
    wrap(<AccessScreen client={client()} owner="role" ownerId={3} />)
    await screen.findByRole('grid')
    const group = cell(/^Users and roles, Access/)
    expect(group).toHaveAccessibleName(/Tick its keys one by one/)
    press(group, ' ')
    expect(screen.queryByRole('region', { name: 'Unsaved changes' })).toBeNull()        // deny
    press(cell(/^View users, Access/), ' ')
    expect(bar()).toHaveTextContent('Users and roles: give “View users”')               // admit
  })

  it('M8: Advanced: all keys has no "Grant all" and its ticks wait in the same change bar, saved with one reason', async () => {
    const c = client()
    wrap(<RoleAccessTab client={c} roleId={3} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Advanced: all keys' }))
    await screen.findByRole('textbox', { name: 'Search permissions' })
    expect(screen.queryByText('Grant all permissions')).toBeNull()
    expect(screen.queryByText('Select all in this group')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()                    // no Save of its own
    fireEvent.click(screen.getByRole('checkbox', { name: /Manage roles/ }))
    expect(bar()).toHaveTextContent('Users and roles: give “Manage roles”')
    fireEvent.click(screen.getByRole('button', { name: 'Back to the matrix' }))
    await screen.findByRole('grid')
    expect(bar()).toHaveTextContent('1 unsaved change')                                 // the same draft
    fireEvent.change(within(bar()).getByRole('textbox', { name: /Reason/ }), { target: { value: 'runs roles' } })
    await act(async () => { fireEvent.click(within(bar()).getByRole('button', { name: 'Save' })) })
    expect(c.changeRoleAccess).toHaveBeenCalledWith(3, { reason: 'runs roles', base_version: 1, keys: { add: ['identity.roles.manage'], remove: [] } })
  })
})

describe('UX round 2: H2 preview words', () => {
  it('an action is counted inside the holder\'s View; View of the rows you see', () => {
    expect(previewWords({ rows: 19, of: 24, for: 'Eve Editor', action: 'write', within: 'theirs' }, false, 'edit'))
      .toBe('Eve Editor may edit 19 of the 24 rows they see')
    expect(previewWords({ rows: 3, of: 120, for: null, action: 'write', within: 'yours' }, false, 'edit'))
      .toBe('As you: of the 120 rows you can see, holders may edit 3 (inside this View)')
    expect(previewWords({ rows: 40, of: 120, for: 'Ray Reader' }, true, 'see')).toBe('For Ray Reader: this shows 40 of the 120 rows you can see')
  })
})

describe('UX round 2: sheets', () => {
  function PanelInSheet({ onSheet }: { onSheet: (o: boolean) => void }) {
    const [panel, setPanel] = useState(true)
    return (
      <Sheet open onOpenChange={onSheet} title="Role">
        <SidePanel open={panel} title="Rows" onClose={() => setPanel(false)} panel={<input aria-label="In the panel" />}>
          <button type="button">In the page</button>
        </SidePanel>
      </Sheet>
    )
  }
  it('M2: Escape closes the panel only (focus in it, or in the page beside it); the next Escape the sheet', async () => {
    const onSheet = vi.fn()
    render(<PanelInSheet onSheet={onSheet} />)
    const input = screen.getByRole('textbox', { name: 'In the panel' })
    act(() => input.focus())
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByRole('complementary', { name: 'Rows' })).toBeNull()
    expect(onSheet).not.toHaveBeenCalled()                                                // deny: the sheet stays
    const page = screen.getByRole('button', { name: 'In the page' })
    act(() => page.focus())
    fireEvent.keyDown(page, { key: 'Escape' })
    await waitFor(() => expect(onSheet).toHaveBeenCalledWith(false))                     // admit: nothing inner left
  })
  it('M2: with focus in the page beside an open panel, Escape still closes the panel first', () => {
    const onSheet = vi.fn()
    render(<PanelInSheet onSheet={onSheet} />)
    const page = screen.getByRole('button', { name: 'In the page' })
    act(() => page.focus())
    fireEvent.keyDown(page, { key: 'Escape' })
    expect(screen.queryByRole('complementary', { name: 'Rows' })).toBeNull()
    expect(onSheet).not.toHaveBeenCalled()
  })
  it('M6: in a sheet the change bar docks at its bottom, outside the scrolling body; elsewhere it sticks to the page', () => {
    const changes = [{ id: 'a', text: 'Company, Contact, Region › Create · Edit · Delete (9 boxes): take away “Add and change contacts”' }]
    const { unmount } = wrap(<Sheet open onOpenChange={() => {}} title="Role"><p>Matrix</p>
      <ChangeBar changes={changes} onDiscard={() => {}} onSave={() => {}} /></Sheet>)
    const docked = bar()
    expect(docked.closest('[data-sheet-dock]')).not.toBeNull()
    expect(docked.closest('.overflow-y-auto:not(section)')).toBeNull()
    expect(docked).not.toHaveClass('sticky')
    expect(within(docked).getByText(/Company, Contact, Region/)).not.toHaveClass('truncate')  // whole lines, never cut
    unmount()
    wrap(<ChangeBar changes={changes} onDiscard={() => {}} onSave={() => {}} />)
    expect(bar()).toHaveClass('sticky')
  })
})

type Rec = { id: number; name: string; active: boolean; version: number }
const rec: Rec = { id: 1, name: 'Acme', active: true, version: 2 }
const columns: ColumnDef<Rec, unknown>[] = [{ accessorKey: 'name', header: 'Name' }]
const fields: FieldSpec[] = [{ name: 'name', label: 'Name' }]
const schema = z.object({ name: z.string() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }

describe('UX round 2: H3/H4 a record says up front what this person may do to it', () => {
  const page = (allowed: ResourceClient<Rec, Rec, Rec>['allowed'], base: string) => {
    const client = { basePath: base, list: vi.fn(async () => ({ items: [rec], total: 1 })), update: vi.fn(), exportPath: () => '', allowed,
      meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }),
    } as unknown as ResourceClient<Rec, Rec, Rec>
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ViewsProvider client={views}>
      <PermissionProvider can={() => true}>
        <CrudPage<Rec, Rec, Rec> title="Contacts" singular="contact" client={client} columns={columns} writePermission="w" createSchema={schema}
          updateSchema={schema} fields={fields} emptyValues={{ name: '' }} toFormValues={(r) => ({ name: r.name })} />
      </PermissionProvider></ViewsProvider></QueryClientProvider>)
    return client
  }
  it('denied by a data rule: read-only with the reason before any typing, values as text, Deactivate greyed with its reason', async () => {
    const why = 'You may see this contact but not change it: your Edit rows are While Active.'
    const gone = 'You may see this contact but not remove it: your Delete rows are None.'
    const allowed = vi.fn(async () => ({ write: { allowed: false, code: 'data_rule.write_denied', reason: why },
      remove: { allowed: false, code: 'data_rule.delete_denied', reason: gone } }))
    page(allowed, '/h3a')
    fireEvent.click(await screen.findByText('Acme'))
    const sheet = await screen.findByRole('dialog')
    expect(await within(sheet).findByText(why)).toBeInTheDocument()
    expect(allowed).toHaveBeenCalledWith(1)
    expect(within(sheet).getByLabelText('Name')).toHaveTextContent('Acme')               // H4: text, not a grey input
    expect(within(sheet).queryByRole('textbox')).toBeNull()
    expect(within(sheet).queryByRole('button', { name: 'Save' })).toBeNull()
    expect(within(sheet).getByText('Read only', { selector: 'span' })).toBeInTheDocument()
    const menu = await openMoreActions(sheet)
    const deactivate = within(menu).getByRole('menuitem', { name: /Deactivate…/ })
    expect(deactivate).toHaveAttribute('aria-disabled', 'true')
    expect(within(menu).getByText(gone)).toBeInTheDocument()
  })
  it('allowed: the form is editable and Deactivate offered', async () => {
    const allowed = vi.fn(async () => ({ write: { allowed: true, code: null, reason: null }, remove: { allowed: true, code: null, reason: null } }))
    page(allowed, '/h3b')
    fireEvent.click(await screen.findByText('Acme'))
    const sheet = await screen.findByRole('dialog')
    await waitFor(() => expect(allowed).toHaveBeenCalled())
    expect(await within(sheet).findByRole('textbox', { name: 'Name' })).toBeEnabled()
    expect(within(sheet).getByRole('button', { name: 'Save' })).toBeInTheDocument()
    await chooseMoreAction(/Deactivate…/, sheet)
    expect(await screen.findByRole('alertdialog')).toBeInTheDocument()
  })
})
