import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, whyNotFromMe, type IdentityClient, type PermissionGroup } from './index'
import { PermissionEditor, changesOf } from './identity/PermissionEditor'
import { RolePermissionsTab } from './identity/RolePermissionsTab'
import { UserPermissionsTab } from './identity/UserPermissionsTab'

// The permission editor (P1.1b, ≈ ABP's permission dialog) and the person's Permissions tab around it. Every refusal has
// its admission beside it.

const node = (key: string, label: string, held: boolean, parent: string | null = null, children: PermissionGroup['permissions'] = [],
  zones: string[] | null = null) => ({ key, label, held, parent, requires_feature: null, zones, children })
const GROUPS: PermissionGroup[] = [
  { name: 'shop', label: 'Shop', permissions: [node('shop.read', 'View the shop', true, null, [node('shop.operate', 'Operate the shop', false, 'shop.read')])] },
  { name: 'books', label: 'Books', permissions: [node('books.read', 'View the books', true, null, [node('books.close', 'Close the books', true, 'books.read')], ['intranet'])] },
]

function Editor({ initial = [], locked, removeNeedsHeld, onSet }: {
  initial?: string[]; locked?: Map<string, string[]>; removeNeedsHeld?: boolean; onSet: (s: Set<string>) => void
}) {
  const [value, setValue] = useState(new Set(initial))
  return <PermissionEditor groups={GROUPS} value={value} locked={locked} removeNeedsHeld={removeNeedsHeld}
    onChange={(s) => { setValue(s); onSet(s) }} />
}
const box = (name: RegExp) => screen.getByRole('checkbox', { name })

describe('PermissionEditor', () => {
  it('a key included in a broader one says so in words, and "held here" only while the broader one is ticked', () => {
    const create = { ...node('shop.create', 'Create orders', true, 'shop.read'), included_in: [{ key: 'shop.operate', label: 'Operate the shop' }] }
    const groups: PermissionGroup[] = [{ name: 'shop', label: 'Shop', permissions: [
      node('shop.read', 'View the shop', true, null, [node('shop.operate', 'Operate the shop', true, 'shop.read'), create])] }]
    const { rerender } = render(<PermissionEditor groups={groups} value={new Set(['shop.read'])} onChange={() => {}} />)
    const words = 'Included in “Operate the shop”: whoever holds it holds this one too.'
    expect(screen.getByText(words, { exact: false })).toBeInTheDocument()               // admit: in words
    expect(screen.queryByText(/Held here through it/)).toBeNull()                         // deny: Operate not ticked
    expect(screen.getAllByText(/Included in/)).toHaveLength(1)                            // deny: only that key says it
    rerender(<PermissionEditor groups={groups} value={new Set(['shop.read', 'shop.operate'])} onChange={() => {}} />)
    expect(screen.getByText(/Held here through it/)).toBeInTheDocument()                 // admit: ticked
  })

  it('a key you do not hold cannot be ticked; one you hold can, with its parents', () => {
    const onSet = vi.fn()
    render(<Editor onSet={onSet} />)
    expect(box(/Operate the shop/)).toBeDisabled()                   // deny: not held
    expect(screen.getByText(/you do not hold it/)).toBeInTheDocument()
    fireEvent.mouseDown(screen.getByRole('tab', { name: /Books/ }), { button: 0 })
    fireEvent.click(box(/Close the books/))                         // admit: held; its parent comes with it
    expect([...onSet.mock.lastCall![0]].sort()).toEqual(['books.close', 'books.read'])
  })

  it('Grant all and Select all in this group tick only what you hold', () => {
    const onSet = vi.fn()
    render(<Editor onSet={onSet} />)
    fireEvent.click(box(/Grant all permissions/))
    expect([...onSet.mock.lastCall![0]].sort()).toEqual(['books.close', 'books.read', 'shop.read'])  // not shop.operate
    fireEvent.click(box(/Select all in this group/))                // Shop is the open tab: untick its keys
    expect([...onSet.mock.lastCall![0]].sort()).toEqual(['books.close', 'books.read'])
  })

  it('unticking a parent unticks its children; a role key is removed even unheld, a person key only when held', () => {
    const onSet = vi.fn()
    const { unmount } = render(<Editor initial={['shop.read', 'shop.operate']} onSet={onSet} />)
    fireEvent.click(box(/View the shop/))                            // a role: both go
    expect([...onSet.mock.lastCall![0]]).toEqual([])
    unmount()
    render(<Editor initial={['shop.read', 'shop.operate']} removeNeedsHeld onSet={onSet} />)
    expect(box(/Operate the shop/)).toBeDisabled()                   // deny: a person's unheld key stays
    fireEvent.click(box(/View the shop/))
    expect([...onSet.mock.lastCall![0]]).toEqual(['shop.operate'])   // admit: the held parent goes
  })

  it('keys from a role are ticked, locked and say where from', () => {
    render(<Editor locked={new Map([['shop.read', ['Clerk']]])} onSet={vi.fn()} />)
    expect(box(/View the shop/)).toBeChecked()
    expect(box(/View the shop/)).toBeDisabled()
    expect(screen.getByText(/from Clerk/)).toBeInTheDocument()
  })

  it('a zoned key says where it counts from; an unzoned one says nothing', () => {
    render(<Editor onSet={vi.fn()} />)
    expect(screen.queryByText(/only from/)).toBeNull()               // Shop: no zone
    fireEvent.mouseDown(screen.getByRole('tab', { name: /Books/ }), { button: 0 })
    expect(screen.getByText(/only from intranet/)).toBeInTheDocument()
  })

  it('search finds by label or key across the groups', () => {
    render(<Editor onSet={vi.fn()} />)
    fireEvent.change(screen.getByRole('textbox', { name: 'Search permissions' }), { target: { value: 'close' } })
    expect(box(/Close the books/)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox', { name: /View the shop/ })).toBeNull()
    fireEvent.change(screen.getByRole('textbox', { name: 'Search permissions' }), { target: { value: 'zzz' } })
    expect(screen.getByText(/No permission matches/)).toBeInTheDocument()
  })

  it('changesOf is the delta', () => {
    expect(changesOf(new Set(['a', 'b']), new Set(['b', 'c']))).toEqual({ add: ['c'], remove: ['a'] })
  })
})

function stub(over: Partial<IdentityClient> = {}): IdentityClient {
  return {
    me: async () => ({ user_id: 'me-uuid', name: 'Ava', permissions: [] }),
    permissionTree: async () => GROUPS,
    userPermissions: async (id: number) => ({ user_id: id, user_active: true, history: [], keys: [
      { key: 'shop.read', label: 'View the shop', direct_grant_id: null, sources: [{ kind: 'role', role_id: 3, role_label: 'Clerk', role_zone: 'intranet' }] },
      { key: 'books.read', label: 'View the books', direct_grant_id: 9, sources: [{ kind: 'direct', role_id: null, role_label: null, role_zone: null }] },
    ] }),
    changeUserPermissions: vi.fn(async () => ({})), resetUserPermissions: vi.fn(async () => ({})),
    ...over,
  } as unknown as IdentityClient
}
function renderTab(client: IdentityClient, user: { id: number; user_id: string }) {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={() => true}><NoticeScope><UserPermissionsTab client={client} user={user} /></NoticeScope></PermissionProvider>
  </QueryClientProvider>)
}

describe('UserPermissionsTab', () => {
  it('on your own record nothing can be changed, with the reason', async () => {
    const client = stub()
    renderTab(client, { id: 1, user_id: 'me-uuid' })
    expect(await screen.findByText('These are your own permissions: another administrator changes them.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Reset to role permissions/ })).toHaveAttribute('aria-disabled', 'true')
    expect(box(/Grant all permissions/)).toBeDisabled()
  })

  it('on someone else: a direct key is saved as a delta, Reset takes the direct keys back', async () => {
    const client = stub()
    renderTab(client, { id: 2, user_id: 'other' })
    expect(await screen.findByText(/from Clerk \(intranet only\)/)).toBeInTheDocument()  // the role's zone, said
    fireEvent.mouseDown(screen.getByRole('tab', { name: /Books/ }), { button: 0 })
    fireEvent.click(await screen.findByRole('checkbox', { name: /Close the books/ }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Save/ })) })
    expect(client.changeUserPermissions).toHaveBeenCalledWith(2, { add: ['books.close'], remove: [] })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Reset to role permissions/ })) })
    expect(client.resetUserPermissions).toHaveBeenCalledWith(2)
    expect(within(screen.getByRole('tab', { name: /Shop/ })).getByText('1')).toBeInTheDocument()  // the role's key counts
  })
})

describe('RolePermissionsTab: where the role counts from (network zone)', () => {
  function roleStub(zones: string[], roleZone: string | null) {
    return stub({
      rolePermissions: async (id: number) => ({ role_id: id, role_active: true, role_zone: roleZone, keys: ['shop.read'], history: [] }),
      network: async () => ({ zones }),
      changeRoleZone: vi.fn(async () => ({})),
      changeRolePermissions: vi.fn(async () => ({})),
    } as unknown as Partial<IdentityClient>)
  }
  function renderRole(client: IdentityClient, can = true) {
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PermissionProvider can={() => can}><NoticeScope><RolePermissionsTab client={client} roleId={4} /></NoticeScope></PermissionProvider>
    </QueryClientProvider>)
  }

  it('picks a zone and saves it; Save waits for a change', async () => {
    const client = roleStub(['intranet', 'vpn'], null)
    renderRole(client)
    const save = await screen.findByRole('button', { name: /Save network/ })
    expect(save).toHaveAttribute('aria-disabled', 'true')             // nothing changed
    const pick = screen.getByRole('combobox', { name: 'Counts from' })
    expect(pick).toHaveTextContent('Anywhere')
    fireEvent.keyDown(pick, { key: 'ArrowDown' })
    fireEvent.click(await screen.findByRole('option', { name: 'intranet only' }))
    expect(pick).toHaveTextContent('intranet only')
    const ready = screen.getByRole('button', { name: /Save network/ })  // re-rendered: no longer a disabled reason
    expect(ready).not.toHaveAttribute('aria-disabled')
    await act(async () => { fireEvent.click(ready) })
    expect(client.changeRoleZone).toHaveBeenCalledWith(4, 'intranet')
  })

  it('without the manage key the zone cannot be changed', async () => {
    renderRole(roleStub(['intranet'], 'intranet'), false)
    expect(await screen.findByRole('combobox', { name: 'Counts from' })).toBeDisabled()
  })

  it('no zone configured: says the role counts from anywhere, no picker', async () => {
    renderRole(roleStub([], null))
    expect(await screen.findByText(/No network zones are configured/)).toBeInTheDocument()
    expect(screen.queryByRole('combobox', { name: 'Counts from' })).toBeNull()
  })
})

describe('whyNotFromMe', () => {
  it('a key held elsewhere says where and the address seen; any other key has no reason', () => {
    const why = whyNotFromMe({ network: { ip: '203.0.113.9', zones: [] }, elsewhere: { 'identity.users.read': ['intranet', 'vpn'] } })
    expect(why('identity.users.read')).toBe('Available only from intranet or vpn; this connection came from 203.0.113.9.')
    expect(why('contacts.read')).toBeNull()
    expect(whyNotFromMe({ elsewhere: { k: ['intranet'] } })('k')).toMatch(/an unknown address/)
    expect(whyNotFromMe({ network: { ip: '10.10.1.5', ingress: 'public', zones: [] }, elsewhere: { k: ['intranet'] } })('k'))
      .toBe('Available only from intranet; this connection came from 10.10.1.5 via public.')
  })
})
