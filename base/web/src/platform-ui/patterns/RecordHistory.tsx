import { EmptyState } from '../primitives/States'
import { Stack } from '../primitives/Layout'
import { Muted, Text } from '../primitives/Text'
import { formatDateTime } from '../primitives/format'
import type { FieldMeta } from '../resource/listMeta'
import { queryKeys } from '../resource/queryKeys'
import type { AuditEntry } from '../resource/ResourceClient'
import { QueryState } from './QueryState'
import { Section } from './Section'
import { useLookup } from './useRecord'

/** A field's values in words (field → value → label), where the field has labelled values: History says
 *  "Waiting → Read" as the page does, not "PENDING → PROCESSED". */
export type HistoryValues = Record<string, Record<string, string>>

/** The labels a page already declares, merged (a later source wins): the list's /meta `enum_labels`, a form field's
 *  `options`, a status map as StatusBadge takes it ({ value: { label } }), per field. */
export function historyValues({ meta, fields, maps }: {
  meta?: readonly Pick<FieldMeta, 'name' | 'enum_labels'>[]
  fields?: readonly { name: string; options?: readonly { value: string; label: string }[] }[]
  maps?: Record<string, Record<string, { label: string }>>
}): HistoryValues {
  const out: HistoryValues = {}
  const put = (name: string, pairs: [string, string][]) => { if (pairs.length) out[name] = { ...out[name], ...Object.fromEntries(pairs) } }
  for (const f of meta ?? []) put(f.name, Object.entries(f.enum_labels ?? {}))
  for (const f of fields ?? []) put(f.name, (f.options ?? []).map((o) => [String(o.value), o.label]))
  for (const [name, map] of Object.entries(maps ?? {})) put(name, Object.entries(map).map(([v, m]) => [v, m.label]))
  return out
}

const show = (v: unknown, labels?: Record<string, string>): string => {
  if (v === null || v === undefined || v === '') return '—'
  if (labels && Array.isArray(v)) return v.length ? v.map((x) => show(x, labels)).join(', ') : '—'
  if (typeof v === 'object') return JSON.stringify(v)
  return labels?.[String(v)] ?? String(v)  // a value with no label (an old one, say) as it is
}

/** The reason a plain create / edit / import writes is the operation's key (services.py `_reason`): in words, or left
 *  out where the entry already says it ("Created", the changes). A workflow step or a person's reason stays as written. */
const OPERATION_WORDS: Record<string, string | null> = {
  create: null, update: null, deactivate: 'Deactivated', 'import.csv': 'Imported from a CSV file',
}
export function reasonWords(reason: string | null | undefined): string | null {
  if (!reason) return null
  return Object.hasOwn(OPERATION_WORDS, reason) ? OPERATION_WORDS[reason] : reason  // own keys only: not "constructor"
}

function Changes({ e, id, values }: { e: AuditEntry; id: number; values?: HistoryValues }) {
  // the record's own creation; a create of something else on it is not: a row attached to a record carries its
  // record_key (a record file; its reason says which file), or the id is another's
  if (e.action === 'create') {
    const other = typeof e.after?.record_key === 'string' || (e.after?.id !== undefined && String(e.after.id) !== String(id))
    return other ? (e.reason ? null : <Muted as="p">Added</Muted>) : <Muted as="p">Created</Muted>
  }
  // a print (record-pdf.md §12.5): who and which document, never a value
  if (e.action === 'print') return <Muted as="p">Printed{typeof e.after?.document === 'string' ? `: ${e.after.document}` : ''}</Muted>
  const keys = Object.keys(e.after ?? e.before ?? {})
  return (
    <Text as="ul" tone="soft">
      {keys.map((k) => (
        <Text key={k} as="li" wrap="break"><Text weight="medium">{k}</Text>: {show(e.before?.[k], values?.[k])} → {show(e.after?.[k], values?.[k])}</Text>
      ))}
    </Text>
  )
}

/** Who changed what and when (FR-OB-53), newest first, for one record of a resource.
 *  `version` in the key refreshes it after a save; `values` puts a field's values in the page's words (historyValues). */
export function RecordHistory({ resource, id, version, values }: {
  resource: { basePath: string; history: (id: number) => Promise<AuditEntry[]> }
  id: number
  version?: number
  values?: HistoryValues
}) {
  const q = useLookup([...queryKeys.audit(resource, id), version], () => resource.history(id), { errors: 'inline' })
  return (
    <Section title="History" plain className="text-sm">
      {!q.data ? <QueryState q={q} skeleton="h-16">{() => null}</QueryState> : !q.data.length ? (
        <EmptyState title="No changes recorded" className="py-4" />
      ) : (
        <Stack as="ol" gap={2} size="xs">
          {q.data.map((e) => (
            <li key={e.id} className="rounded-md border border-neutral-100 p-2">
              <Text as="p" tone="body">
                {formatDateTime(e.at)} · {e.user_name}
                {reasonWords(e.reason) && <Text tone="faint"> · {reasonWords(e.reason)}</Text>}
              </Text>
              <Changes e={e} id={id} values={values} />
            </li>
          ))}
        </Stack>
      )}
    </Section>
  )
}

