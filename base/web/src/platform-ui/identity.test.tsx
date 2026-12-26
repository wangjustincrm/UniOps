import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { z } from 'zod'
import { CrudPage, IDENTITY_ERRORS, NoticeScope, PermissionProvider, SchemaForm, ViewsProvider, createIdentityClient, messageFor, type IdentityClient } from './index'
import { errorText } from './resource/businessError'
import { UserRolesTab } from './identity/UserRolesTab'
import type { HttpClient, ResourceClient } from './resource/ResourceClient'
import { chooseMoreAction } from './testing'

// The base's identity screens (identity/): any module mounts them over its own HttpClient; the refusals of the
// identity service (user_role.self / user_role.escalation / role.permission_escalation) read in words, with the keys.

const refusal = (code: string, details: Record<string, unknown> = {}) => ({ body: { error: { code, message: `server: ${code}`, details } } })

describe('a message names the refusal\'s details', () => {
  it('fills {keys} from the details, a list joined', () => {
    const text = errorText(refusal('user_role.escalation', { keys: ['shop.operate', 'shop.void'] }), IDENTITY_ERRORS)
    expect(text).toBe('You can only grant or revoke a role whose permissions you all hold yourself. You do not hold: shop.operate, shop.void.')
    expect(errorText(refusal('role.permission_escalation', { keys: ['a.b'] }), IDENTITY_ERRORS)).toContain('You do not hold: a.b.')
    expect(errorText(refusal('user_role.self'), IDENTITY_ERRORS)).toBe('You cannot grant or revoke your own roles; another administrator has to.')
  })

  it('a detail missing: the server\'s own words, never a bare {keys}', () => {
    expect(errorText(refusal('user_role.escalation'), IDENTITY_ERRORS)).toBe('server: user_role.escalation')
    expect(messageFor({ code: 'x', message: 'm', details: { n: 3 } }, { x: 'n is {n}' })).toBe('n is 3')
    expect(messageFor({ code: 'y', message: 'm', details: {} }, { x: 'n is {n}' })).toBe('m')  // no message of its own
  })
})

describe('#12: an e-mail address someone else has', () => {
  it('is said on the Email field, in plain words', async () => {
    const onSubmit = vi.fn(async () => { throw refusal('user.email_taken', { field: 'email' }) })
    render(<SchemaForm schema={z.object({ email: z.string() })} fields={[{ name: 'email', label: 'Email' }]}
      defaultValues={{ email: 'Ray@Example.com' }} errorMessages={IDENTITY_ERRORS} onSubmit={onSubmit} />)
    fireEvent.click(screen.getByText('Save'))
    expect(await screen.findByText('Another user already has this e-mail address.')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Email' })).toHaveAttribute('aria-invalid', 'true')  // on the field itself
    expect(screen.queryByText('server: user.email_taken')).toBeNull()  // deny: never the server's code words
  })
})

describe('createIdentityClient', () => {
  it('asks the module\'s own HttpClient, relative to its base', async () => {
    const http = { get: vi.fn(async () => ({}) as never), post: vi.fn(async () => ({}) as never), put: vi.fn(async () => ({}) as never),
      patch: vi.fn(async () => ({}) as never) } satisfies HttpClient
    const c = createIdentityClient(http)
    await c.me(); await c.userRoles(4); await c.grantRole(4, 9); await c.revokeRole(4, 11)
    await c.changeRolePermissions(2, { add: ['a'], remove: ['b'] }); await c.userPermissions(4)
    await c.changeUserPermissions(4, { add: ['x'], remove: [] }); await c.resetUserPermissions(4)
    await c.users.list({ page: 1, pageSize: 5 })
    expect(http.get).toHaveBeenCalledWith('/me')
    expect(http.get).toHaveBeenCalledWith('/identity/users/4/roles')
    expect(http.post).toHaveBeenCalledWith('/identity/users/4/roles', { role_id: 9 })
    expect(http.post).toHaveBeenCalledWith('/identity/users/4/roles/11/revoke')
    expect(http.patch).toHaveBeenCalledWith('/identity/roles/2/permissions', { add: ['a'], remove: ['b'] })
    expect(http.get).toHaveBeenCalledWith('/identity/users/4/permissions')
    expect(http.patch).toHaveBeenCalledWith('/identity/users/4/permissions', { add: ['x'], remove: [] })
    expect(http.post).toHaveBeenCalledWith('/identity/users/4/permissions/reset')
    expect(http.put).not.toHaveBeenCalled()  // the exact-set PUT is gone
    expect((http.get as ReturnType<typeof vi.fn>).mock.calls.some(([p]) => String(p).startsWith('/identity/users?'))).toBe(true)
  })
})

const grant = { id: 7, role_id: 3, role_key: 'clerk', role_label: 'Clerk', role_active: true, granted_at: '2026-12-01T10:00:00Z',
  granted_by_name: 'Ava', revoked_at: null, revoked_by_name: null }

function stub(over: Partial<IdentityClient> = {}): IdentityClient {
  return {
    me: async () => ({ user_id: 'me-uuid', name: 'Ava', permissions: [] }),
    userRoles: async (id: number) => ({ user_id: id, live: [grant], history: [grant] }),
    roles: { list: async () => ({ items: [{ id: 5, label: 'Admin' }], total: 1 }) },
    grantRole: vi.fn(), revokeRole: vi.fn(),
    ...over,
  } as unknown as IdentityClient
}

function renderTab(client: IdentityClient, user: { id: number; user_id: string }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><PermissionProvider can={() => true}>
    <NoticeScope><UserRolesTab client={client} user={user} /></NoticeScope>
  </PermissionProvider></QueryClientProvider>)
}

describe('UserRolesTab', () => {
  it('no role given directly: says just that (a unit may still give some), never "may do nothing"', async () => {
    renderTab(stub({ userRoles: async (id: number) => ({ user_id: id, live: [], history: [] }) } as Partial<IdentityClient>), { id: 2, user_id: 'x' })
    expect(await screen.findByText('No roles given directly')).toBeInTheDocument()
    expect(screen.queryByText(/may do nothing/)).toBeNull()
  })
  it('on the person\'s own record: Grant and Revoke are disabled, with the reason', async () => {
    const client = stub()
    renderTab(client, { id: 1, user_id: 'me-uuid' })
    expect(await screen.findByText('These are your own roles: another administrator changes them.')).toBeInTheDocument()
    const revoke = screen.getByRole('button', { name: /Revoke/ })
    expect(revoke).toHaveAttribute('aria-disabled', 'true')
    await act(async () => { fireEvent.click(revoke) })
    expect(client.revokeRole).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: /Grant/ })).toHaveAttribute('aria-disabled', 'true')
  })

  it('on someone else\'s record: Revoke runs, and a refusal names the missing keys', async () => {
    const revokeRole = vi.fn(async () => { throw refusal('user_role.escalation', { keys: ['shop.operate'] }) })
    renderTab(stub({ revokeRole } as Partial<IdentityClient>), { id: 2, user_id: 'someone-else' })
    expect(await screen.findByText("A change counts on this person's next request.")).toBeInTheDocument()
    const revoke = screen.getByRole('button', { name: /Revoke/ })
    expect(revoke).not.toHaveAttribute('aria-disabled', 'true')
    await act(async () => { fireEvent.click(revoke) })
    expect(revokeRole).toHaveBeenCalledWith(2, 7)
    expect(await screen.findByText(/You do not hold: shop\.operate\./)).toBeInTheDocument()
  })
})

// ── CrudPage deactivateLabel ────────────────────────────────────────────────
type Rec = { id: number; name: string; active: boolean; version: number }
const schema = z.object({ name: z.string() })
const views = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn() }

function renderCrud(deactivateLabel?: string) {
  const client = { basePath: `/crud-${deactivateLabel ?? 'default'}`, exportPath: () => '',
    list: async () => ({ items: [{ id: 1, name: 'A', active: true, version: 1 }], total: 1 }),
    meta: async () => ({ version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }),
  } as unknown as ResourceClient<Rec, Rec, Rec>
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={qc}><ViewsProvider client={views}><PermissionProvider can={() => true}>
    <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={[{ accessorKey: 'name', header: 'Name' }]} writePermission="w"
      createSchema={schema} updateSchema={schema} fields={[{ name: 'name', label: 'Name' }]} emptyValues={{ name: '' }}
      toFormValues={(r) => ({ ...r })} deactivateLabel={deactivateLabel} />
  </PermissionProvider></ViewsProvider></QueryClientProvider>)
}

describe('CrudPage deactivateLabel', () => {
  it('default: Deactivate', async () => {
    renderCrud()
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    await chooseMoreAction('Deactivate…', sheet)
    const confirm = await screen.findByRole('alertdialog')
    expect(within(confirm).getByText('Deactivate this record?')).toBeInTheDocument()
    expect(within(confirm).getByRole('button', { name: 'Deactivate' })).toBeInTheDocument()
  })

  it('a page\'s own word: Retire', async () => {
    renderCrud('Retire')
    fireEvent.click(await screen.findByText('A'))
    const sheet = await screen.findByRole('dialog')
    await chooseMoreAction('Retire…', sheet)
    const confirm = await screen.findByRole('alertdialog')
    expect(within(confirm).getByText('Retire this record?')).toBeInTheDocument()
    expect(within(confirm).getByRole('button', { name: 'Retire' })).toBeInTheDocument()
    await waitFor(() => expect(within(confirm).queryByRole('button', { name: 'Deactivate' })).toBeNull())
  })
})
