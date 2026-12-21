import { useCallback, useEffect, useRef } from 'react'
import type { AuditEntry, ResourceClient } from '../resource/ResourceClient'
import type { ListMeta } from '../resource/listMeta'
import type { FieldLevels } from './fieldAccess'

/** Asked by a form when a newer version changed none of the fields it edits: may something kept from this person have
 *  changed between the two? Only a sure "no" (false) lets the form take the new version by itself. */
export type WithheldSince = (seen: number, now: number) => Promise<boolean>

/** The fields whose value this person does not get whole: hidden or masked for them, or sensitive (masked for everyone). */
export function keptFields(levels: FieldLevels, meta: ListMeta | undefined): Set<string> {
  return new Set([
    ...Object.entries(levels ?? {}).filter(([, l]) => l.level !== 'read_only').map(([n]) => n),
    ...(meta?.sensitive ?? []).map((s) => s.path.split('.')[0]),
  ])
}

/** An ISO time in microseconds (the server writes them; Date keeps milliseconds only, and two flushes can share one). */
export function micros(iso: string): number {
  const m = /^(.*?)(?:\.(\d+))?(Z|[+-]\d\d:?\d\d)$/.exec(iso)
  if (!m) return Date.parse(iso) * 1000
  return Date.parse(m[1] + m[3]) * 1000 + Number((m[2] ?? '').padEnd(6, '0').slice(0, 6))
}

/** Whether the audit history may hold a change of a kept field after the version whose row was written at `since`.
 *
 *  Not every version has an audit row of its own: a part's change moves its root's version with none on the root (parts.py:
 *  "No audit row of its own"), and so does `touch` (commands.py). A count alone cannot tell such a version apart, so the
 *  history must show exactly one entry per version since, plus the seen version's own (its entry is written after its row's
 *  updated_at, in the same flush; an earlier flush's entry is before it, to the microsecond). Anything else, more or fewer,
 *  is not known: yes. */
export function mayHaveChanged(entries: AuditEntry[], since: string, versions: number, kept: ReadonlySet<string>): boolean {
  const from = micros(since)
  const after = entries.filter((e) => micros(e.at) >= from)
  if (after.length !== versions + 1) return true
  return after.slice(0, -1)
    .some((e) => !!e.withheld || [...Object.keys(e.before ?? {}), ...Object.keys(e.after ?? {})].some((k) => kept.has(k)))
}

/** `WithheldSince` for one record of a resource: nothing kept from the person → no at once; else read from its history.
 *  No history, no times on the row, or its levels not read yet → not known, so yes. */
export function useWithheldSince(client: Pick<ResourceClient<never, never, never>, 'history'>, row: { version?: number }, levels: FieldLevels,
  meta: ListMeta | undefined): WithheldSince {
  const written = useRef(new Map<number, string>())  // when each version this page has shown was written
  const latest = useRef({ client, levels, meta })
  useEffect(() => { latest.current = { client, levels, meta } })
  const { id, version, updated_at, created_at } = row as { id: number; version?: number; updated_at?: string | null; created_at?: string }
  useEffect(() => {
    const at = updated_at ?? created_at
    if (version !== undefined && at) written.current.set(version, at)
  }, [version, updated_at, created_at])
  return useCallback(async (seen, now) => {
    const { client: c, levels: l, meta: m } = latest.current
    if (!m) return true
    const kept = keptFields(l, m)
    if (!kept.size) return false
    const since = written.current.get(seen)
    if (!since || !m.capabilities?.history) return true
    return mayHaveChanged(await c.history(id), since, now - seen, kept)
  }, [id])
}
