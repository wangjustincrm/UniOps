import { Button } from '../primitives/shell'
import { Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Text } from '../primitives/Text'
import type { AccessEntity, AccessRead, AccessRefusal, FieldLevelKey, FieldSource } from './client'
import { LEVEL_LABEL, draftLevel, fieldChoices, fieldKey, fieldLock, levelWords, restricted, setField } from './fieldsModel'

type Fields = Record<string, FieldLevelKey | null> | undefined

/** Field access (P1.4 §7) under a role's or a unit's matrix: per entity that declares fields, "n restricted" and a
 *  button opening its Fields side panel. */
export function FieldsSummary({ read, fields, onOpen }: { read: AccessRead; fields: Fields; onOpen: (rt: string) => void }) {
  const ents = read.modules.flatMap((m) => m.entities).filter((e) => e.fields?.length)
  if (!ents.length) return null
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <Text size="sm" tone="muted">Fields (hide or lock one field of a record):</Text>
      {ents.map((e) => {
        const n = restricted(e, fields)
        return (
          <Button key={e.record_type} type="button" variant="secondary" size="sm" onClick={() => onOpen(e.record_type)}>
            {e.label}: {n ? `${n} restricted` : 'none restricted'}
          </Button>
        )
      })}
    </div>
  )
}

/** One entity's fields on a role or a unit: each field's choice (Default / Hidden / Masked / Read-only / Editable),
 *  the level it has today in words, choices above your own level disabled with the reason, a refused one marked. */
export function FieldsPanel({ entity, fields, onChange, editable, refusals = [], editKey }: {
  entity: AccessEntity; fields: Fields; onChange?: (next: Record<string, FieldLevelKey | null>) => void; editable: boolean
  refusals?: AccessRefusal[]
  /** A role: whether it gives the entity's Edit key (as drafted); without it a field is Read-only at most. A unit: null. */
  editKey?: boolean | null
}) {
  const masked = (entity.fields ?? []).some((f) => f.masked_allowed)
  return (
    <Stack gap={4}>
      <Text size="sm" tone="muted">
        Hidden: not shown anywhere.{masked ? ' Masked: shown masked, never revealed.' : ''} Read-only: shown, not changed.
        Default: the field's own level. The most visible level among a person's roles wins.
        {editKey === false ? ' This role does not give the Edit key, so a visible field is read-only.' : ''}
      </Text>
      {(entity.fields ?? []).map((f) => {
        const lv = draftLevel(entity, f, fields)
        const lock = fieldLock(f, f.level)
        const refused = refusals.find((r) => r.part === 'field' && r.record_type === entity.record_type && r.field === f.name)
        const choices = fieldChoices(f, editKey)
        const above = choices.some((c) => c.disabled)
        return (
          <div key={f.name} className="flex flex-col gap-1 border-b border-neutral-100 pb-3">
            <label htmlFor={`fa-${fieldKey(entity.record_type, f.name)}`} className="text-sm font-medium text-neutral-900">{f.label}</label>
            <Select id={`fa-${fieldKey(entity.record_type, f.name)}`} aria-label={f.label} className="w-56"
              value={lv ?? 'default'} options={choices} disabled={!editable || !!lock}
              onChange={(v) => onChange?.(setField(fields, entity, f, v === 'default' || v === null ? null : v as FieldLevelKey))} />
            <Text size="xs" tone="muted">Now: {levelWords(f.level, f, editKey)}{f.level === null ? '' : ' (set here)'}.</Text>
            {lock ? <Text size="xs" tone="muted">{lock}</Text>
              : above && editable && f.yours && (
                <Text size="xs" tone="muted">You see {f.label} {LEVEL_LABEL[f.yours].toLowerCase()} yourself: choices above that are disabled.</Text>
              )}
            {refused && <Text size="xs" tone="danger">Refused: {refused.message}</Text>}
          </div>
        )
      })}
    </Stack>
  )
}

const sourceName = (s: FieldSource) => (s.kind === 'direct' ? 'Given directly'
  : s.kind === 'org_unit' ? `${s.role_label} (through ${s.org_unit_name})` : s.role_label ?? '—')

/** A person's fields (Users → a person → Access): per entity, each field's level from here and where it comes from —
 *  each role, unit or direct key giving View (read) or Edit (write), the level it gives, and whether it counts here. */
export function PersonFields({ read }: { read: AccessRead }) {
  const ents = read.modules.flatMap((m) => m.entities).filter((e) => e.fields?.length)
  if (!ents.length) return null
  return (
    <Stack gap={3}>
      <Text weight="medium">Fields</Text>
      {ents.map((e) => (
        <table key={e.record_type} className="w-full text-left text-sm" aria-label={`${e.label}: fields`}>
          <caption className="text-left text-sm font-medium text-neutral-700">{e.label}</caption>
          <thead><tr className="text-xs text-neutral-600"><th className="py-1">Field</th><th>Level here</th><th>From</th></tr></thead>
          <tbody>
            {(e.fields ?? []).map((f) => (
              <tr key={f.name} className="border-t border-neutral-100 align-top">
                <td className="py-1 pr-2">{f.label}</td>
                <td className="pr-2">{f.level ? LEVEL_LABEL[f.level] : '—'}</td>
                <td>
                  {(f.sources ?? []).length === 0 ? 'Nothing gives the key' : (
                    <ul>
                      {(f.sources ?? []).map((s, i) => (
                        <li key={i}>{sourceName(s)} ({s.key === 'read' ? 'View' : 'Edit'} key): {s.words ?? LEVEL_LABEL[s.level]}
                          {s.counts_here ? '' : `, not from here${s.role_zone ? ` (only from ${s.role_zone})` : ''}`}</li>
                      ))}
                    </ul>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ))}
    </Stack>
  )
}
