import { z } from 'zod'
import { CrudPage } from '../patterns/CrudPage'
import type { FieldSpec } from '../patterns/SchemaForm'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import { Badge } from '../primitives/shell'
import { IDENTITY_ERRORS, type IdentityClient, type RoleCreate, type RoleRead, type RoleUpdate } from './client'
import { DataAccessTab } from './DataAccessTab'
import { RolePermissionsTab } from './RolePermissionsTab'

const col = columnsOf<RoleRead>()
const description = z.string().trim().max(1000).nullable().optional()
const createSchema = z.object({
  key: z.string().trim().regex(/^[A-Za-z][A-Za-z0-9_]{1,99}$/, 'Letters, digits and _ (2 to 100); never changed'),
  label: z.string().trim().min(1, 'Required').max(255),
  description,
  is_default: z.boolean(),
})
const updateSchema = z.object({ label: z.string().trim().min(1, 'Required').max(255), description, is_default: z.boolean() })
const fields: FieldSpec[] = [
  { name: 'key', label: 'Key', required: true },
  { name: 'label', label: 'Name', required: true },
  { name: 'description', label: 'Description', type: 'textarea' },
  // R5: making a role default gives its keys to every new user, so the server asks that you hold them all
  { name: 'is_default', label: 'Default: given to every new user', type: 'checkbox' },
]
const columns: ColumnDef<RoleRead, unknown>[] = [
  col.text('label', 'Name'),
  col.text('key', 'Key'),
  { accessorKey: 'system', header: 'System', cell: ({ row }) => (row.original.system ? 'Yes' : '—') },
  { accessorKey: 'is_default', header: 'Default', cell: ({ row }) => (row.original.is_default ? <Badge variant="info">Default</Badge> : '—') },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Badge variant={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Retired'}</Badge> },
]

/** Roles: create, rename, mark Default, retire (a retired role grants nothing and is never brought back). Its permissions are on the
 *  record's Permissions tab, as the modules define them. Any module mounts it with its own identity client. */
export function RolesPage({ client }: { client: IdentityClient }) {
  return (
    <CrudPage<RoleRead, RoleCreate, RoleUpdate>
      title="Roles" singular="role" client={client.roles} columns={columns}
      writePermission="identity.roles.manage" createSchema={createSchema} updateSchema={updateSchema}
      fields={fields} immutableOnEdit={['key']} deactivateLabel="Retire"
      emptyValues={{ key: '', label: '', description: '', is_default: false }}
      toFormValues={(r) => ({ ...r, description: r.description ?? '' })}
      errorMessages={IDENTITY_ERRORS} openAfterCreate="permissions"
      recordTitle={(r) => r.label} recordSubtitle={(r) => r.key}
      detailTabs={(r, details) => [{ ...details, label: 'Properties' },
        { id: 'permissions', label: 'Permissions', render: () => <RolePermissionsTab client={client} roleId={r.id} /> },
        { id: 'data-access', label: 'Data access', render: () => <DataAccessTab client={client} owner="role" ownerId={r.id} /> }]}
    />
  )
}
