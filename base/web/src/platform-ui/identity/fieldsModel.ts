import type { AccessEntity, AccessFieldRow, AccessRead, FieldChange, FieldLevelKey } from './client'

// Field access (P1.4 §7) on the role and unit screens: a field's level per owner, in the same draft, change bar and
// one save as the keys and rows. Draft key: "record type|field"; value: the new level (null: back to Default).

export const LEVEL_LABEL: Record<FieldLevelKey, string> = { hidden: 'Hidden', masked: 'Masked', read_only: 'Read-only', editable: 'Editable' }
export const LEVEL_RANK: Record<FieldLevelKey, number> = { hidden: 0, masked: 1, read_only: 2, editable: 3 }
export const fieldKey = (rt: string, name: string) => `${rt}|${name}`

/** A field's level on this owner as the draft has it (null: Default). */
export function draftLevel(e: AccessEntity, f: AccessFieldRow, fields: Record<string, FieldLevelKey | null> | undefined) {
  const k = fieldKey(e.record_type, f.name)
  return fields && k in fields ? fields[k] : f.level
}

/** "Default (Editable)" or the level's name. */
export const levelWords = (lv: FieldLevelKey | null, f: AccessFieldRow) => (lv === null ? `Default (${LEVEL_LABEL[f.default]})` : LEVEL_LABEL[lv])

/** How many of an entity's fields are below Editable here ("1 restricted"). */
export function restricted(e: AccessEntity, fields: Record<string, FieldLevelKey | null> | undefined): number {
  return (e.fields ?? []).filter((f) => (draftLevel(e, f, fields) ?? f.default) !== 'editable').length
}

/** Why a field's choice is not yours to make (§6.1): your own level must be at least the old and the new one. */
export function fieldLock(f: AccessFieldRow, lv: FieldLevelKey | null): string | null {
  if (!f.yours) return null
  const now = lv ?? f.default
  if (LEVEL_RANK[f.yours] < LEVEL_RANK[now]) {
    return `You see ${f.label} ${LEVEL_LABEL[f.yours].toLowerCase()} yourself: you cannot change a level above yours.`
  }
  return null
}

/** The choices for a field: Default, Hidden, Masked (a sensitive field only), Read-only, Editable — those above your
 *  own level disabled. */
export function fieldChoices(f: AccessFieldRow) {
  const yours = f.yours ? LEVEL_RANK[f.yours] : 3
  const levels: FieldLevelKey[] = ['hidden', ...(f.masked_allowed ? ['masked' as const] : []), 'read_only', 'editable']
  return [{ value: 'default', label: `Default: ${LEVEL_LABEL[f.default]}`, disabled: LEVEL_RANK[f.default] > yours },
    ...levels.map((lv) => ({ value: lv, label: LEVEL_LABEL[lv], disabled: LEVEL_RANK[lv] > yours }))]
}

/** The change bar's lines: "Contact › Phone: Default → Hidden". */
export function fieldLines(read: AccessRead, fields: Record<string, FieldLevelKey | null> | undefined) {
  const out: { id: string; text: string }[] = []
  for (const e of read.modules.flatMap((m) => m.entities)) {
    for (const f of e.fields ?? []) {
      const k = fieldKey(e.record_type, f.name)
      if (!fields || !(k in fields)) continue
      const words = (lv: FieldLevelKey | null) => (lv === null ? 'Default' : LEVEL_LABEL[lv])
      out.push({ id: `field:${k}`, text: `${e.label} › ${f.label}: ${words(f.level)} → ${words(fields[k])}` })
    }
  }
  return out
}

export function fieldPatch(fields: Record<string, FieldLevelKey | null> | undefined): FieldChange[] {
  return Object.entries(fields ?? {}).sort().map(([k, level]) => {
    const [record_type, field] = k.split('|')
    return { record_type, field, level }
  })
}

/** A draft's field change, dropped when it is the saved value again. */
export function setField(fields: Record<string, FieldLevelKey | null> | undefined, e: AccessEntity, f: AccessFieldRow,
  lv: FieldLevelKey | null): Record<string, FieldLevelKey | null> {
  const next = { ...(fields ?? {}) }
  const k = fieldKey(e.record_type, f.name)
  if (lv === f.level) delete next[k]
  else next[k] = lv
  return next
}
