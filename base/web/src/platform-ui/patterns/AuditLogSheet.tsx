import { useQuery } from '@tanstack/react-query'
import { Collapsible } from '../primitives/Collapsible'
import { DetailList } from '../primitives/DetailList'
import { Sheet } from '../primitives/Sheet'
import { Tabs } from '../primitives/Tabs'
import { Text } from '../primitives/Text'
import { formatDateTime } from '../primitives/format'

/** An audit log as the server gives it (≈ ABP's AuditLog with its actions and entity changes). Any module's. */
export interface AuditLogDetailShape {
  id: string
  kind: string
  name?: string | null
  correlation_id: string
  user_name?: string | null
  /** Login-as: the real person who acted as `user_name`. */
  impersonator_name?: string | null
  role?: string | null
  /** The network zones of `client_ip`, as the server resolved them. */
  network_zones?: string[] | null
  client_ip?: string | null
  browser_info?: string | null
  http_method?: string | null
  url?: string | null
  route?: string | null
  http_status?: number | null
  execution_time: string
  execution_duration_ms?: number | null
  error_code?: string | null
  exceptions?: string | null
  actions: { id: number; service_name: string; method_name: string; parameters?: unknown; execution_time: string }[]
  changes: EntityChangeShape[]
  /** Changes of this request the reader may not see (counted, never named). */
  changes_hidden?: number
  /** Why the actions' parameters are left out (the reader may not see all the request changed); absent: shown. */
  parameters_withheld?: string | null
}
export interface EntityChangeShape {
  id: number; at: string; user_name?: string; action: string; entity: string; entity_id?: string | null
  before?: Record<string, unknown> | null; after?: Record<string, unknown> | null; reason?: string | null
  /** How the server names the record (the audit log's changes): its type's label and its title. */
  record_type_label?: string; record_title?: string
  /** Fields hidden from the reader, left out of before / after. */
  withheld?: number
}

const json = (v: unknown) => (v === undefined || v === null ? '—' : typeof v === 'object' ? JSON.stringify(v, null, 2) : String(v))
const Pre = ({ children }: { children: string }) => (
  <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded bg-neutral-50 p-2 font-mono text-xs text-neutral-800">{children}</pre>
)

/** ≈ ABP's EntityChange → PropertyChanges: each changed property, before → after (whole values). */
export function EntityChangeDiff({ change }: { change: EntityChangeShape }) {
  const keys = [...new Set([...Object.keys(change.before ?? {}), ...Object.keys(change.after ?? {})])]
    .filter((k) => change.action !== 'update' || json(change.before?.[k]) !== json(change.after?.[k]))
  return (
    <table className="w-full text-xs">
      <thead><tr className="text-left text-neutral-500"><th className="py-1 pr-2 font-medium">Property</th><th className="py-1 pr-2 font-medium">Before</th><th className="py-1 font-medium">After</th></tr></thead>
      <tbody>
        {keys.map((k) => (
          <tr key={k} className="border-t border-neutral-100 align-top">
            <td className="py-1 pr-2 font-medium text-neutral-800">{k}</td>
            <td className="py-1 pr-2 font-mono break-all text-neutral-600">{json(change.before?.[k])}</td>
            <td className="py-1 font-mono break-all text-neutral-900">{json(change.after?.[k])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** Who did it: the person, and the real person behind a Login-as. */
export const auditWho = (d: Pick<AuditLogDetailShape, 'user_name' | 'impersonator_name'>) =>
  d.impersonator_name ? `${d.impersonator_name} acting as ${d.user_name ?? 'someone'}` : d.user_name ?? 'system'

/** One audit log in a sheet (≈ ABP Pro's detail: Overall / Actions / Changes). `load` fetches it by its id. A change
 *  without values (named only) is a line; changes the reader may not see are counted (`changes_hidden`). */
export function AuditLogSheet({ id, load, open, onOpenChange }: {
  id: string | null; load: (id: string) => Promise<AuditLogDetailShape>; open: boolean; onOpenChange: (open: boolean) => void
}) {
  const q = useQuery({ queryKey: ['audit-log', id], queryFn: () => load(id!), enabled: open && !!id })
  const d = q.data
  const title = d ? (d.kind === 'request' ? `${d.http_method ?? ''} ${d.route ?? d.url ?? ''}` : `${d.kind}: ${d.name ?? ''}`) : 'Audit log'
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title={title} size="lg"
      description={d ? `${formatDateTime(d.execution_time)} · ${auditWho(d)} · correlation ${d.correlation_id}` : undefined}>
      {q.isLoading && <Text tone="soft">Loading…</Text>}
      {q.error != null && <Text tone="danger">Could not load this audit log.</Text>}
      {d && (
        <Tabs ariaLabel="Audit log" defaultValue="overall" items={[
          { value: 'overall', label: 'Overall', content: (
            <div className="flex flex-col gap-3">
              <DetailList items={[
                ['Kind', d.kind], ['User', d.user_name ?? '—'],
                ...(d.impersonator_name ? [['Login-as by', d.impersonator_name] as [string, string]] : []),
                ['Role', d.role ?? '—'], ['Method', d.http_method ?? '—'],
                ['Route', d.route ?? '—'], ['URL', d.url ?? '—'], ['Status', d.http_status != null ? String(d.http_status) : '—'],
                ['Duration', d.execution_duration_ms != null ? `${d.execution_duration_ms} ms` : '—'], ['Client IP', d.client_ip ?? '—'],
                ['Network zones', d.network_zones?.length ? d.network_zones.join(', ') : '—'],
                ['Browser', d.browser_info ?? '—'], ['Error', d.error_code ?? '—'], ['Correlation id', d.correlation_id],
              ]} />
              {d.exceptions && <Collapsible title="Exception" defaultOpen><Pre>{d.exceptions}</Pre></Collapsible>}
            </div>
          ) },
          { value: 'actions', label: 'Actions', count: d.actions.length, content: (
            <div className="flex flex-col gap-2">
              {d.actions.length === 0 && <Text tone="soft">No service action ran.</Text>}
              {d.actions.length > 0 && d.parameters_withheld && <Text tone="soft">{d.parameters_withheld}</Text>}
              {d.actions.map((a) => (d.parameters_withheld
                ? <Text key={a.id}>{`${a.service_name}.${a.method_name}`}</Text>
                : <Collapsible key={a.id} title={`${a.service_name}.${a.method_name}`}><Pre>{json(a.parameters)}</Pre></Collapsible>
              ))}
            </div>
          ) },
          { value: 'changes', label: 'Entity changes', count: d.changes.length + (d.changes_hidden ?? 0), content: (
            <div className="flex flex-col gap-2">
              {d.changes.length === 0 && !d.changes_hidden && <Text tone="soft">No record changed.</Text>}
              {d.changes.map((c) => {
                const title = `${c.record_type_label || c.entity} ${c.record_title || c.entity_id || ''} · ${c.action}${c.reason ? ` — ${c.reason}` : ''}`
                return c.before === undefined && c.after === undefined
                  ? <Text key={c.id} as="p" size="sm">{title}</Text>
                  : (
                    <Collapsible key={c.id} title={title}>
                      <EntityChangeDiff change={c} />
                      {!!c.withheld && <Text as="p" size="xs" tone="soft">{c.withheld === 1 ? '1 field' : `${c.withheld} fields`} not shown to you.</Text>}
                    </Collapsible>
                  )
              })}
              {!!d.changes_hidden && (
                <Text as="p" size="sm" tone="soft">
                  {d.changes_hidden === 1 ? '1 change' : `${d.changes_hidden} changes`} you may not see.
                </Text>
              )}
            </div>
          ) },
        ]} />
      )}
    </Sheet>
  )
}
