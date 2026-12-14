import { z } from 'zod'
import { Badge, CrudPage, columnsOf, type ColumnDef, type FieldSpec } from '@uniops/base-ui'
import { IDENTITY_ERRORS, rolesClient, type RoleCreate, type RoleRead, type RoleUpdate } from './identityApi'
import { RolePermissionsTab } from './RolePermissionsTab'

const col = columnsOf<RoleRead>()
const description = z.string().trim().max(1000).nullable().optional()
const createSchema = z.object({
  key: z.string().trim().regex(/^[A-Za-z][A-Za-z0-9_]{1,99}$/, 'Letters, digits and _ (2 to 100); never changed'),
  label: z.string().trim().min(1, 'Required').max(255),
  description,
})
const updateSchema = z.object({ label: z.string().trim().min(1, 'Required').max(255), description })
const fields: FieldSpec[] = [
  { name: 'key', label: 'Key', required: true },
  { name: 'label', label: 'Name', required: true },
  { name: 'description', label: 'Description', type: 'textarea' },
]
const columns: ColumnDef<RoleRead, unknown>[] = [
  col.text('label', 'Name'),
  col.text('key', 'Key'),
  { accessorKey: 'system', header: 'System', cell: ({ row }) => (row.original.system ? 'Yes' : '—') },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Badge variant={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Retired'}</Badge> },
]

/** Roles: create, rename, retire (Deactivate: a retired role grants nothing and is never brought back). Its
 *  permissions are on the record's Permissions tab, as the modules define them. */
export default function RolesPage() {
  return (
    <CrudPage<RoleRead, RoleCreate, RoleUpdate>
      title="Roles" singular="role" client={rolesClient} columns={columns}
      writePermission="identity.roles.manage" createSchema={createSchema} updateSchema={updateSchema}
      fields={fields} immutableOnEdit={['key']}
      emptyValues={{ key: '', label: '', description: '' }}
      toFormValues={(r) => ({ ...r, description: r.description ?? '' })}
      errorMessages={IDENTITY_ERRORS} openAfterCreate="permissions"
      recordTitle={(r) => r.label} recordSubtitle={(r) => r.key}
      detailTabs={(r, details) => [details, { id: 'permissions', label: 'Permissions', render: () => <RolePermissionsTab roleId={r.id} /> }]}
    />
  )
}
