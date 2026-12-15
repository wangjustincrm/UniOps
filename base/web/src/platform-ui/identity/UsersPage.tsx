import { z } from 'zod'
import { KeyRound } from 'lucide-react'
import { CrudPage } from '../patterns/CrudPage'
import { RowActions } from '../patterns/RowActions'
import { Icon } from '../primitives/Icon'
import { requestOpen } from '../resource/viewRequests'
import type { FieldSpec } from '../patterns/SchemaForm'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import { Badge } from '../primitives/shell'
import { IDENTITY_ERRORS, type IdentityClient, type UserCreate, type UserRead, type UserUpdate } from './client'
import { UserPermissionsTab } from './UserPermissionsTab'
import { UserOrgUnitsTab } from './UserOrgUnitsTab'
import { UserRolesTab } from './UserRolesTab'

const col = columnsOf<UserRead>()
const email = z.string().trim().email('An email address').max(255).nullable().optional().or(z.literal(''))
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
    cell: ({ row }) => <Badge variant={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Deactivated'}</Badge> },
]

/** Users: who may sign in. Deactivated: refused on their next request. Their roles, organization units and their
 *  permissions (what the roles and units give, and keys given directly) are on the record's tabs; the row's Permissions action opens that tab. Any
 *  module mounts it with its own identity client (createIdentityClient over the module's HttpClient). */
export function UsersPage({ client }: { client: IdentityClient }) {
  return (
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
        { id: 'permissions', label: 'Permissions', render: () => <UserPermissionsTab client={client} user={r} /> }]}
      rowActions={(r) => <RowActions actions={[{ key: 'permissions', label: 'Permissions', icon: <Icon icon={KeyRound} />,
        permission: 'identity.users.read', onAction: () => requestOpen(client.users.basePath, r.id, 'permissions') }]} />}
    />
  )
}
