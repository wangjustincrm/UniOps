import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Badge } from '../primitives/shell'
import { DateRangeField, type DateRangeValue } from '../primitives/DateRangeField'
import { DetailList } from '../primitives/DetailList'
import { FacetFilter } from '../primitives/FacetFilter'
import { Sheet } from '../primitives/Sheet'
import { Text } from '../primitives/Text'
import { columnsOf } from '../primitives/columns'
import type { ColumnDef } from '../primitives/DataTable'
import { formatDateTime } from '../primitives/format'
import type { Filter } from '../resource/querySpec'
import { useListMeta, type ListMeta } from '../resource/listMeta'
import { EntityChangeDiff, auditWho, type EntityChangeShape } from './AuditLogSheet'
import { ListPage, type ListResource } from './ListPage'
import { RefLink } from './RefLink'
import type { RecordKey } from './recordNav'

/** One change as the Changes tab lists it (audit-log note §3.4): who changed which record, when, why. The server
 *  decides which rows the reader sees (§3.5) and how each record is named. */
export interface AuditChangeRow {
  id: number
  at: string
  user_name: string
  /** Login-as: the real person behind `user_name`. */
  impersonator_name: string | null
  action: string
  entity: string
  entity_id: string | null
  reason: string | null
  audit_log_id: string | null
  /** The record type's key (a part's change: its root's); null: a table that is no record type. */
  record_type: string | null
  record_type_label: string
  /** The record's title, or "#<id>" (no title, or a field the reader may not see). */
  record_title: string
  /** Where to open it: only while the reader may. */
  record: RecordKey | null
  record_state: 'open' | 'deleted' | 'hidden'
}

/** One change with its values: sensitive ones masked, fields hidden from the reader left out and counted. */
export interface AuditChangeEntry extends AuditChangeRow {
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  withheld: number
}

/** The Changes tab's meta: the record types this reader may filter by (their tables and labels). */
type ChangesMeta = ListMeta & { record_types?: { entity: string; label: string }[] }

const ACTIONS = [{ value: 'create', label: 'Created' }, { value: 'update', label: 'Changed' }, { value: 'delete', label: 'Deleted' }]
const ACTION_BADGE: Record<string, 'success' | 'neutral' | 'danger'> = { create: 'success', update: 'neutral', delete: 'danger' }
const LOGIN_AS = [{ value: 'login_as', label: 'Made through Login-as' }]

/** "N fields you may not see." */
export const hiddenFields = (n: number) => `${n === 1 ? '1 field' : `${n} fields`} you may not see.`

/** The changed record: a link while the reader may open it, else its name, and "Deleted" when it is gone. */
export function ChangeRecord({ change }: { change: Pick<AuditChangeRow, 'record' | 'record_title' | 'record_state'> }) {
  if (change.record) return <RefLink record={change.record} readable>{change.record_title}</RefLink>
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span>{change.record_title}</span>
      {change.record_state === 'deleted' && <Badge variant="neutral">Deleted</Badge>}
    </span>
  )
}

const col = columnsOf<AuditChangeRow>()
const columns: ColumnDef<AuditChangeRow, unknown>[] = [
  col.datetime('at', 'Time'),
  { accessorKey: 'user_name', header: 'Who', cell: ({ row: { original: r } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      <span>{r.user_name}</span>
      {r.impersonator_name && <Badge variant="warning">Login-as by {r.impersonator_name}</Badge>}
    </span>
  ) },
  { accessorKey: 'action', header: 'Action', cell: ({ row: { original: r } }) => (
    <Badge variant={ACTION_BADGE[r.action] ?? 'neutral'}>{ACTIONS.find((a) => a.value === r.action)?.label ?? r.action}</Badge>
  ) },
  { accessorKey: 'entity', header: 'Record type', cell: ({ row: { original: r } }) => r.record_type_label },
  { id: 'record', header: 'Record', enableSorting: false, cell: ({ row: { original: r } }) => <ChangeRecord change={r} /> },
  col.text('reason', 'Reason'),
]

function changeFilters(dates: DateRangeValue, types: string[], actions: string[], only: string[]): Filter[] {
  const f: Filter[] = []
  if (dates.from) f.push({ field: 'at', op: 'between', value: [dates.from, `${dates.to ?? dates.from}T23:59:59`] })
  if (types.length) f.push({ field: 'entity', op: 'in', value: types })
  if (actions.length) f.push({ field: 'action', op: 'in', value: actions })
  if (only.includes('login_as')) f.push({ field: 'login_as', op: 'eq', value: 'true' })
  return f
}

/** One change in a sheet: who, when, the record (a link while the reader may open it) and its values before → after. */
export function AuditChangeSheet({ id, load, open, onOpenChange }: {
  id: number | null; load: (id: number) => Promise<AuditChangeEntry>; open: boolean; onOpenChange: (open: boolean) => void
}) {
  const q = useQuery({ queryKey: ['audit-change', id], queryFn: () => load(id!), enabled: open && id !== null })
  const c = q.data
  const label = ACTIONS.find((a) => a.value === c?.action)?.label ?? c?.action
  return (
    <Sheet open={open} onOpenChange={onOpenChange} size="lg"
      title={c ? `${c.record_type_label} ${c.record_title} · ${label}` : 'Change'}
      description={c ? `${formatDateTime(c.at)} · ${auditWho(c)}` : undefined}>
      {q.isLoading && <Text tone="soft">Loading…</Text>}
      {q.error != null && <Text tone="danger">Could not load this change.</Text>}
      {c && (
        <div className="flex flex-col gap-3">
          <DetailList items={[
            ['Record', <ChangeRecord key="r" change={c} />], ['Record type', c.record_type_label], ['Action', label ?? '—'],
            ['Who', c.user_name], ...(c.impersonator_name ? [['Login-as by', c.impersonator_name] as [string, string]] : []),
            ['Reason', c.reason ?? '—'],
          ]} />
          <EntityChangeDiff change={c as EntityChangeShape} />
          {c.withheld > 0 && <Text as="p" size="sm" tone="soft">{hiddenFields(c.withheld)}</Text>}
        </div>
      )}
    </Sheet>
  )
}

/** The Changes tab: every change of a record the reader may read (all of them with `audit.read_all`), with its
 *  record linked, filtered by when, record type, action and Login-as; a row opens the change. */
export function AuditChangesList({ resource, load }: {
  resource: ListResource<AuditChangeRow>; load: (id: number) => Promise<AuditChangeEntry>
}) {
  const meta = useListMeta(resource).data as ChangesMeta | undefined
  const [dates, setDates] = useState<DateRangeValue>({ from: null, to: null })
  const [types, setTypes] = useState<string[]>([])
  const [actions, setActions] = useState<string[]>([])
  const [only, setOnly] = useState<string[]>([])
  const [opened, setOpened] = useState<number | null>(null)
  const typeOptions = (meta?.record_types ?? []).map((t) => ({ value: t.entity, label: t.label }))
  const toolbar = (
    <>
      <DateRangeField value={dates} onChange={setDates} label="When" />
      <FacetFilter title="Record type" options={typeOptions} selected={types} onChange={setTypes} />
      <FacetFilter title="Action" options={ACTIONS} selected={actions} onChange={setActions} />
      <FacetFilter title="Login-as" options={LOGIN_AS} selected={only} onChange={setOnly} />
    </>
  )
  const filters = changeFilters(dates, types, actions, only)
  return (
    <>
      <ListPage<AuditChangeRow> key={JSON.stringify(filters)} resource={resource} title="Changes" columns={columns}
        fixed={filters.length ? filters : undefined} toolbar={() => toolbar} onRowClick={(r) => setOpened(r.id)}
        emptyTitle="No change you may see" />
      <AuditChangeSheet id={opened} load={load} open={opened !== null} onOpenChange={(o) => { if (!o) setOpened(null) }} />
    </>
  )
}
