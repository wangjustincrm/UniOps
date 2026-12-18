import { useState } from 'react'
import { StackedBarChart, type BarColumn } from '../primitives/StackedBarChart'
import { Cluster, Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import type { RollupClient, RollupLevel } from '../resource/rollupApi'
import { QueryState } from './QueryState'
import { useLookup } from './useRecord'

// A roll-up over a tree as a bar per node (a Home page's "contacts per unit"): one level at a time, a bar opens the
// level below it, the path back above. The numbers are the server's (rollup.py): only the records this person could
// open, each counted once per node.

export interface RollupChartProps {
  client: RollupClient
  /** The chart's name (read aloud, the table's caption), e.g. "Contacts per unit". */
  label: string
  /** What a record is called, plural and one: "contacts" / "contact" ("12 contacts have no unit."). */
  records: string
  record: string
  /** What a node of the tree is called: "unit" ("in North itself (not in a unit below)"). Default: "group". */
  node?: string
  /** The split's values as series, in the server's order (e.g. Active / Not active); none: one bar of the count. */
  split?: { value: unknown; label: string }[]
  /** The bar's series when there is no split. Default: "Records". */
  countLabel?: string
  height?: number
}

const series = (p: RollupChartProps) => (p.split?.length ? p.split.map((s, i) => ({ key: `s${i}`, label: s.label }))
  : [{ key: 'count', label: p.countLabel ?? 'Records' }])

function columnsOf(level: RollupLevel, p: RollupChartProps): BarColumn[] {
  return level.rows.map((r) => ({
    key: String(r.id), label: r.name,
    values: p.split?.length && r.split ? Object.fromEntries(r.split.map((s, i) => [`s${i}`, s.count])) : { count: r.count },
  }))
}

const measured = (m: unknown): boolean => typeof m === 'object' && m !== null && typeof (m as { count?: unknown }).count === 'number'

/** The level has the shape the chart reads (a 200 with another body, e.g. a proxy's page, must not crash the tab). */
function readable(level: unknown): level is RollupLevel {
  if (typeof level !== 'object' || level === null) return false
  const l = level as Partial<RollupLevel>
  return Array.isArray(l.rows) && l.rows.every((r) => measured(r) && typeof r.name === 'string')
    && measured(l.unfiled) && (l.here == null || measured(l.here))
}

export function RollupChart(props: RollupChartProps) {
  const { client, label, records } = props
  const many = (n: number) => `${n} ${n === 1 ? props.record : records}`
  const node = props.node ?? 'group'
  const [trail, setTrail] = useState<{ id: number; name: string }[]>([])
  const parent = trail.at(-1) ?? null
  const q = useLookup(['platform-rollup', client.path, parent?.id ?? null], () => client.level(parent?.id ?? null))
  const back = (n: number) => setTrail((t) => t.slice(0, n))
  return (
    <Stack gap={2}>
      {trail.length > 0 && (
        <Cluster gap={1} aria-label="Where in the tree">
          <button type="button" className="text-sm font-medium text-primary-700 hover:underline" onClick={() => back(0)}>All</button>
          {trail.map((n, i) => (
            <span key={n.id} className="text-sm">
              <span aria-hidden className="text-neutral-400"> › </span>
              {i === trail.length - 1
                ? <span aria-current="location" className="font-medium text-neutral-800">{n.name}</span>
                : <button type="button" className="font-medium text-primary-700 hover:underline" onClick={() => back(i + 1)}>{n.name}</button>}
            </span>
          ))}
        </Cluster>
      )}
      <QueryState q={q}>
        {(level) => {
          if (!readable(level)) return <Text size="sm" tone="danger" role="alert">Could not read the totals</Text>
          const open = (c: BarColumn) => {
            const row = level.rows.find((r) => String(r.id) === c.key)
            if (row?.more) setTrail((t) => [...t, { id: row.id, name: row.name }])
          }
          const notes = [
            level.here && level.here.count > 0 ? `${many(level.here.count)} in ${parent?.name} itself (not in a ${node} below).` : null,
            !parent && level.unfiled.count > 0 ? `${many(level.unfiled.count)} ${level.unfiled.count === 1 ? 'has' : 'have'} no ${node}.` : null,
            ...Object.values(level.withheld ?? {}),
          ].filter(Boolean)
          return (
            <Stack gap={2}>
              <StackedBarChart label={parent ? `${label}: ${parent.name}` : label} series={series(props)} columns={columnsOf(level, props)}
                onOpen={level.rows.some((r) => r.more) ? open : undefined} height={props.height}
                emptyText={`No ${records} you can see here`} />
              {level.rows.some((r) => r.more) && <Text size="xs" tone="muted">Open a bar to see the level below it.</Text>}
              {notes.map((n) => <Text key={n} size="sm" tone="muted">{n}</Text>)}
            </Stack>
          )
        }}
      </QueryState>
    </Stack>
  )
}
