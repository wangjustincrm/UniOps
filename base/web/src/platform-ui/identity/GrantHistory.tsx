import { Badge } from '../primitives/shell'
import type { ColumnDef } from '../primitives/DataTable'
import { formatDateTime } from '../primitives/format'
import { LocalTable } from '../primitives/LocalTable'
import type { GrantRow } from './client'

/** Every grant, live or revoked, newest first: the grant rows themselves are the history (never edited, never deleted). */
export function GrantHistory<T extends GrantRow>({ rows, what, label }: {
  rows: T[]
  /** The granted thing's column (a role, a permission). */
  what: ColumnDef<T, unknown>
  label: string
}) {
  const columns: ColumnDef<T, unknown>[] = [
    what,
    { id: 'granted', header: 'Granted', cell: ({ row }) => `${formatDateTime(row.original.granted_at)} · ${row.original.granted_by_name}` },
    // "Status: Active", or "Revoked <when> · <who>" once it is: never "Revoked: Active"
    { id: 'status', header: 'Status', cell: ({ row }) => row.original.revoked_at
      ? `Revoked ${formatDateTime(row.original.revoked_at)} · ${row.original.revoked_by_name ?? ''}`
      : <Badge variant="success">Active</Badge> },
  ]
  return <LocalTable<T> ariaLabel={label} columns={columns} rows={rows} rowKey={(r) => r.id} emptyTitle="No history yet" />
}
