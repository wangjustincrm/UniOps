import { useState } from 'react'
import { z } from 'zod'
import { KeyRound, LockOpen, UserRoundCog } from 'lucide-react'
import { CrudPage } from '../patterns/CrudPage'
import { RowActions } from '../patterns/RowActions'
import { useLookup } from '../patterns/useRecord'
import { Icon } from '../primitives/Icon'
import { requestOpen } from '../resource/viewRequests'
import type { FieldSpec } from '../patterns/SchemaForm'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import { IDENTITY_ERRORS, IMPERSONATION_MINE_KEY, type IdentityClient, type ImpersonationStarted, type UserCreate, type UserRead, type UserUpdate } from './client'
import { LoginAsDialog } from './LoginAsDialog'
import { UserPermissionsTab } from './UserPermissionsTab'
import { UserOrgUnitsTab } from './UserOrgUnitsTab'
import { UserRolesTab } from './UserRolesTab'
import { UserSignInTab } from './UserSignInTab'
import { useCan } from '../patterns/permissions'
import { PersonAccess } from './AccessScreen'
import { Mark } from '../primitives/Mark'

const col = columnsOf<UserRead>()
const email = z.string().trim().email('This is not a valid email address').max(255).nullable().optional().or(z.literal(''))
const createSchema = z.object({
  login: z.string().trim().regex(/^[A-Za-z][A-Za-z0-9._-]{1,99}$/, 'Letters, digits, . _ - (2 to 100)'),
  display_name: z.string().trim().min(1, 'Required').max(255),
  email,
})
const updateSchema = z.object({ display_name: z.string().trim().min(1, 'Required').max(255), email, active: z.boolean() })
const fields: FieldSpec[] = [
  { name: 'login', label: 'Login', required: true },
  { name: 'display_name', label: 'Name', required: true },
  { name: 'email', label: 'Email' },
]
const editFields: FieldSpec[] = [
  { name: 'login', label: 'Login', readOnly: true },
  { name: 'display_name', label: 'Name', required: true },
  { name: 'email', label: 'Email' },
  { name: 'active', label: 'Active', type: 'checkbox' },
]
const columns: ColumnDef<UserRead, unknown>[] = [
  col.text('display_name', 'Name'),
  col.text('login', 'Login'),
  { accessorKey: 'email', header: 'Email', cell: ({ row }) => row.original.email ?? '—' },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Mark of="column" tone={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Deactivated'}</Mark> },
]

/** Users: who may sign in. Deactivated: refused on their next request. Their roles, organization units and their
 *  permissions (what the roles and units give, and keys given directly) are on the record's tabs; the row's Permissions action opens that tab. Any
 *  module mounts it with its own identity client (createIdentityClient over the module's HttpClient).
 *  `onLoginAs`: the app keeps a started Login-as session (sends it in X-Impersonation) — the row's "Log in as" shows
 *  only with it and identity.users.impersonate, disabled on your own row and while you already act as someone (in this tab or another). */
export function UsersPage({ client, onLoginAs }: { client: IdentityClient; onLoginAs?: (session: ImpersonationStarted) => void }) {
  const [loginAs, setLoginAs] = useState<UserRead | null>(null)
  const accountsKey = useCan('identity.users.sign_in'), sessionsKey = useCan('identity.users.sessions')  // P1.3 slice 4
  const unlockKey = useCan('identity.users.unlock')  // only where the provider is hosted
  const signIn = accountsKey || sessionsKey || unlockKey
  const me = useLookup(['identity', 'me'], client.me)
  // a session in another tab refuses a second one too (409 nested): say so on the row, before the dialog
  const mine = useLookup(onLoginAs ? IMPERSONATION_MINE_KEY : null, client.myImpersonation)
  const loginAsState = (r: UserRead) => (me.data?.impersonator || mine.data ? 'End your Login-as session first (the bar at the top).'
    : me.data?.user_id === r.user_id ? 'You cannot log in as yourself.' : !r.active ? 'This person is deactivated.' : null)
  return (
    <>
    <CrudPage<UserRead, UserCreate, UserUpdate>
      title="Users" singular="user" client={client.users} columns={columns}
      writePermission="identity.users.manage" createSchema={createSchema} updateSchema={updateSchema}
      fields={fields} editFields={editFields} immutableOnEdit={['login']}
      emptyValues={{ login: '', display_name: '', email: '' }}
      toFormValues={(r) => ({ ...r, email: r.email ?? '' })}
      errorMessages={IDENTITY_ERRORS} openAfterCreate="roles"
      recordTitle={(r) => r.display_name} recordSubtitle={(r) => r.login}
      detailTabs={(r, details) => [details,
        { id: 'roles', label: 'Roles', render: () => <UserRolesTab client={client} user={r} /> },
        { id: 'org-units', label: 'Organization units', render: () => <UserOrgUnitsTab client={client} user={r} /> },
        { id: 'permissions', label: 'Permissions', render: () => <UserPermissionsTab client={client} user={r} /> },
        { id: 'access', label: 'Access', render: () => <PersonAccess client={client} userId={r.id} /> },
        { id: 'sign-in', label: 'Sign-in', hidden: !signIn, render: () => <UserSignInTab client={client} user={r} /> }]}
      rowActions={(r) => <RowActions actions={[{ key: 'permissions', label: 'Permissions', icon: <Icon icon={KeyRound} />,
        permission: 'identity.users.read', onAction: () => requestOpen(client.users.basePath, r.id, 'permissions') },
        { key: 'unlock', label: 'Unlock', icon: <Icon icon={LockOpen} />, permission: 'identity.users.unlock',
          disabled: me.data?.user_id === r.user_id, disabledReason: 'You cannot unlock yourself.',
          onAction: () => requestOpen(client.users.basePath, r.id, 'sign-in') },
        { key: 'login-as', label: 'Log in as', icon: <Icon icon={UserRoundCog} />, permission: 'identity.users.impersonate',
          hidden: !onLoginAs, disabled: loginAsState(r) !== null, disabledReason: loginAsState(r) ?? undefined,
          onAction: () => setLoginAs(r) }]} />}
    />
    {loginAs && onLoginAs && (
      <LoginAsDialog client={client} user={loginAs} onOpenChange={(o) => { if (!o) setLoginAs(null) }}
        onStarted={(s) => { setLoginAs(null); onLoginAs(s) }} />
    )}
    </>
  )
}
