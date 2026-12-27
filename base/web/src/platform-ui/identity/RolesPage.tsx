import { z } from 'zod'
import { CrudPage } from '../patterns/CrudPage'
import type { FieldSpec } from '../patterns/SchemaForm'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import { IDENTITY_ERRORS, type IdentityClient, type RoleCreate, type RoleRead, type RoleUpdate } from './client'
import { RoleAccessTab } from './RoleAccessTab'
import { RolePeopleTab } from './RolePeopleTab'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { Stack } from '../primitives/Layout'
import { UnheldNotice } from './UnheldNotice'
import { Mark } from '../primitives/Mark'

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
  { accessorKey: 'is_default', header: 'Default', cell: ({ row }) => (row.original.is_default ? <Mark of={null} title="New people get this role">Default</Mark> : '—') },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Mark of="column" tone={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Retired'}</Mark> },
]

/** Everyone's access as a CSV (security review #6): who holds which key and how. It needs both read keys (the server
 *  checks them; the button shows only with both); each export is kept on the audit log. */
export function AccessExport({ client }: { client: IdentityClient }) {
  const users = useCan('identity.users.read')
  if (!users) return null
  return (
    <div>
      <ActionButton size="sm" variant="secondary" permission="identity.roles.read" refreshes={false} errorMessages={IDENTITY_ERRORS}
        onAction={() => client.downloadAccess()}>Export everyone&apos;s access (CSV)</ActionButton>
    </div>
  )
}

/** Roles: create, rename, mark Default, retire (a retired role grants nothing and is never brought back). What it gives is on the record's
 *  Access tab (the matrix; the permission tree under Advanced). Any module mounts it with its own identity client. */
export function RolesPage({ client }: { client: IdentityClient }) {
  return (
    <CrudPage<RoleRead, RoleCreate, RoleUpdate>
      title="Roles" singular="role" client={client.roles} columns={columns}
      writePermission="identity.roles.manage" createSchema={createSchema} updateSchema={updateSchema}
      fields={fields} immutableOnEdit={['key']} deactivateLabel="Retire"
      emptyValues={{ key: '', label: '', description: '', is_default: false }}
      toFormValues={(r) => ({ ...r, description: r.description ?? '' })}
      errorMessages={IDENTITY_ERRORS} openAfterCreate="access"
      notice={<Stack gap={2}><UnheldNotice client={client} /><AccessExport client={client} /></Stack>}
      recordTitle={(r) => r.label} recordSubtitle={(r) => r.key}
      detailTabs={(r, details) => [{ ...details, label: 'Properties' },
        { id: 'access', label: 'Access', render: () => <RoleAccessTab client={client} roleId={r.id} /> },
        { id: 'people', label: 'People', render: () => <RolePeopleTab client={client} roleId={r.id} /> }]}
    />
  )
}
