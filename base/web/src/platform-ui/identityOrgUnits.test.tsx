import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, OrgUnitsPage, PermissionProvider, type IdentityClient } from './index'
import { TreePage } from './patterns/TreePage'
import { UserOrgUnitsTab } from './identity/UserOrgUnitsTab'
import { UserPermissionsTab } from './identity/UserPermissionsTab'
import type { TreeClient, TreeNode } from './resource/treeClient'
import { chooseOption, pickSuggestion } from './testing'

// Organization units (P1.1b slice 3) in the UI: the tree page with a unit's members and roles, a person's units, and
// where a key comes from through a unit. Every refusal has its admission beside it.

const AT = '2026-12-15T10:00:00Z'
const node = (id: number, parent: number | null, name: string, code: string, child_count = 0): TreeNode =>
  ({ id, parent_id: parent, depth: parent === null ? 1 : 2, version: 1, kind: 'unit', name, code, active: true, child_count })
const grant = { granted_at: AT, granted_by_name: 'Ava', revoked_at: null, revoked_by_name: null }
const member = (id: number, userId: number, name: string, unit = 2, path = 'North › Toronto') => ({
  id, ...grant, org_unit_id: unit, org_unit_code: 'TOR', org_unit_name: 'Toronto', org_unit_path: path, org_unit_active: true,
  user_id: userId, user_login: name.toLowerCase(), user_name: name, user_active: true })
const person = (id: number, user_id: string, display_name: string) => ({ id, user_id, display_name, login: display_name.toLowerCase(), active: true })

function tree(over: Partial<TreeClient> = {}): TreeClient {
  return {
    meta: vi.fn(async () => ({ kinds: { unit: ['', 'unit'] }, kind_order: [], coded: { unit: null } })),
    children: vi.fn(async (p: number | null) => (p === null ? [node(1, null, 'North', 'NORTH', 1)] : p === 1 ? [node(2, 1, 'Toronto', 'TOR')] : [])),
    search: vi.fn(async () => [{ ...node(1, null, 'North', 'NORTH', 1), path: [{ id: 1, name: 'North' }] },
      { ...node(3, null, 'East', 'EAST'), path: [{ id: 3, name: 'East' }] }]),
    paths: vi.fn(async (ids: number[]) => Object.fromEntries(ids.map((id) => [String(id), [{ id, name: `Unit ${id}` }]]))),
    add: vi.fn(async () => node(9, null, 'South', 'SOUTH')), rename: vi.fn(), move: vi.fn(), deactivate: vi.fn(), activate: vi.fn(), reviewed: vi.fn(),
    ...over,
  } as TreeClient
}

function stub(over: Record<string, unknown> = {}): IdentityClient {
  return {
    me: async () => ({ user_id: 'me-uuid', name: 'Ava', permissions: [] }),
    users: { list: async () => ({ items: [person(1, 'me-uuid', 'Ava'), person(2, 'u-nia', 'Nia'), person(3, 'u-tom', 'Tom')], total: 3 }) },
    roles: { list: async () => ({ items: [{ id: 5, label: 'Clerk' }, { id: 6, label: 'Reader' }], total: 2 }) },
    orgUnits: tree(),
    orgUnitMembers: async (id: number) => ({ org_unit_id: id, org_unit_active: true, live: [member(11, 1, 'Ava'), member(12, 3, 'Tom')], history: [] }),
    orgUnitRoles: async (id: number) => ({ org_unit_id: id, org_unit_active: true, history: [],
      live: [{ id: 21, ...grant, role_id: 6, role_key: 'reader', role_label: 'Reader', role_active: true, role_zone: 'intranet' }],
      inherited: [{ org_unit_id: 1, org_unit_name: 'North', role_id: 5, role_label: 'Clerk', role_zone: null }] }),
    addOrgUnitMember: vi.fn(async () => ({})), removeOrgUnitMember: vi.fn(async () => ({})),
    addOrgUnitRole: vi.fn(async () => ({})), removeOrgUnitRole: vi.fn(async () => ({})),
    userOrgUnits: async (id: number) => ({ user_id: id, live: [member(12, id, 'Tom')], history: [member(12, id, 'Tom')] }),
    joinOrgUnit: vi.fn(async () => ({})), leaveOrgUnit: vi.fn(async () => ({})),
    ...over,
  } as unknown as IdentityClient
}

function wrap(ui: React.ReactNode, can: (k: string) => boolean = () => true) {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={can}><NoticeScope>{ui}</NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

describe('OrgUnitsPage', () => {
  it("a unit's members: your own row cannot be removed (with the reason), another's can", async () => {
    const client = stub()
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    const members = await screen.findByRole('table', { name: 'Members' })
    const ava = within(members).getByText('Ava (ava)').closest('tr')!
    await waitFor(() => expect(within(ava).getByRole('button', { name: /Remove/ })).toHaveAttribute('aria-disabled', 'true'))
    // Remove and Make manager (slice 4) both say why
    expect(within(ava).getAllByText(/Unavailable: You cannot change your own organization units/)).toHaveLength(2)
    const tom = within(members).getByText('Tom (tom)').closest('tr')!
    await act(async () => { fireEvent.click(within(tom).getByRole('button', { name: /Remove/ })) })
    expect(client.removeOrgUnitMember).toHaveBeenCalledWith(1, 12)
  })

  it('adds a person who is not in it yet', async () => {
    const client = stub()
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    await screen.findByRole('table', { name: 'Members' })
    await pickSuggestion(screen.getByRole('combobox', { name: 'Person to add' }), 'Nia', /Nia/)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Add$/ })) })
    expect(client.addOrgUnitMember).toHaveBeenCalledWith(1, 2)
  })

  it('many people: anyone is found by the search, members are not offered, and your own row is known by your name', async () => {
    const list = vi.fn(async (q: { search?: string }) => (q.search === 'Ava' ? { items: [person(1, 'me-uuid', 'Ava')], total: 1 }
      : q.search ? { items: [person(3, 'u-tom', 'Tom'), person(400, 'u-zed', 'Zed')], total: 2 } : { items: [person(3, 'u-tom', 'Tom')], total: 400 }))
    const client = stub({ users: { list } })
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    const members = await screen.findByRole('table', { name: 'Members' })
    const ava = within(members).getByText('Ava (ava)').closest('tr')!
    await waitFor(() => expect(within(ava).getByRole('button', { name: /Remove/ })).toHaveAttribute('aria-disabled', 'true'))   // deny: me
    expect(within(within(members).getByText('Tom (tom)').closest('tr')!).getByRole('button', { name: /Remove/ })).not.toHaveAttribute('aria-disabled')
    const pick = screen.getByRole('combobox', { name: 'Person to add' })
    fireEvent.click(pick)
    expect(await screen.findByText('Showing the first 50: type to find others.')).toBeInTheDocument()
    const search = screen.getAllByRole('textbox').find((el) => el.getAttribute('aria-controls') === pick.getAttribute('aria-controls'))!
    fireEvent.change(search, { target: { value: 'z' } })
    const zed = await screen.findByRole('option', { name: /Zed/ })
    expect(screen.queryByRole('option', { name: /Tom/ })).toBeNull()                                                       // a member already
    fireEvent.click(zed)
    await waitFor(() => expect(pick).toHaveTextContent('Zed'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Add$/ })) })
    expect(client.addOrgUnitMember).toHaveBeenCalledWith(1, 400)
  })

  it("a unit's roles, with the ones from the units above; Give sends the role", async () => {
    const client = stub()
    wrap(<OrgUnitsPage client={client} />)
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    fireEvent.mouseDown(await screen.findByRole('tab', { name: /Roles/ }), { button: 0 })
    expect(await screen.findByText('Reader (intranet only)')).toBeInTheDocument()
    expect(screen.getByText(/from the units above: Clerk \(from North\)/)).toBeInTheDocument()
    await chooseOption(screen.getByRole('combobox', { name: 'Role to give the unit' }), 'Clerk')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Give$/ })) })
    expect(client.addOrgUnitRole).toHaveBeenCalledWith(1, 5)
  })

  it('without the keys nothing is offered to change', async () => {
    const client = stub()
    wrap(<OrgUnitsPage client={client} />, (k) => k === 'identity.org_units.read')
    fireEvent.click(await screen.findByRole('treeitem', { name: /North/ }))
    await screen.findByRole('table', { name: 'Members' })
    expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull()       // hidden without the members key
    expect(screen.queryByRole('button', { name: /Add organization unit/ })).toBeNull()
  })
})

describe('TreePage: the top level', () => {
  it('a first node is added at the top level by whom may change the tree (the pair)', async () => {
    const client = tree()
    const { unmount } = render(<TreePage title="Units" client={client} kinds={{ unit: { label: 'Unit', icon: 'Building2' } }} canWrite={false} />)
    await screen.findByRole('treeitem', { name: /North/ })
    expect(screen.queryByRole('button', { name: 'Add unit' })).toBeNull()
    unmount()
    render(<TreePage title="Units" client={client} kinds={{ unit: { label: 'Unit', icon: 'Building2' } }} canWrite />)
    await screen.findByRole('treeitem', { name: /North/ })
    expect(await screen.findByText('Add at the top level')).toBeInTheDocument()
    fireEvent.change(screen.getByRole('textbox', { name: 'Name of the new unit' }), { target: { value: 'South' } })
    expect(screen.getByRole('button', { name: 'Add unit' })).toBeDisabled()  // a unit's code is required
    fireEvent.change(screen.getByRole('textbox', { name: 'Code of the new unit' }), { target: { value: 'SOUTH' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Add unit' })) })
    expect(client.add).toHaveBeenCalledWith({ parent_id: null, kind: 'unit', name: 'South', code: 'SOUTH', ref: null })
  })
})

describe('UserOrgUnitsTab', () => {
  it("on your own record nothing changes (with the reason); on another's, Add and Remove send", async () => {
    const client = stub()
    wrap(<UserOrgUnitsTab client={client} user={{ id: 1, user_id: 'me-uuid' }} />)
    expect(await screen.findByText('These are your own units: another administrator changes them.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Remove/ })).toHaveAttribute('aria-disabled', 'true')
  })

  it('admission: on someone else', async () => {
    const client = stub()
    wrap(<UserOrgUnitsTab client={client} user={{ id: 3, user_id: 'u-tom' }} />)
    expect((await screen.findAllByText('North › Toronto')).length).toBeGreaterThan(0)
    await chooseOption(screen.getByRole('combobox', { name: 'Unit to join' }), 'East')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Add$/ })) })
    expect(client.joinOrgUnit).toHaveBeenCalledWith(3, 3)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Remove/ })) })
    expect(client.leaveOrgUnit).toHaveBeenCalledWith(3, 12)
  })
})

describe('a key through a unit', () => {
  it('says the unit that carries the role: "from North → Clerk"', async () => {
    const client = stub({
      permissionTree: async () => [{ name: 'shop', label: 'Shop', permissions: [
        { key: 'shop.read', label: 'View the shop', parent: null, requires_feature: null, zones: null, held: true, children: [] }] }],
      userPermissions: async (id: number) => ({ user_id: id, user_active: true, history: [], keys: [
        { key: 'shop.read', label: 'View the shop', direct_grant_id: null, sources: [
          { kind: 'org_unit', role_id: 5, role_label: 'Clerk', role_zone: null, org_unit_id: 1, org_unit_name: 'North' }] }] }),
    })
    wrap(<UserPermissionsTab client={client} user={{ id: 3, user_id: 'u-tom' }} />)
    expect(await screen.findByText(/from North → Clerk/)).toBeInTheDocument()
  })
})
