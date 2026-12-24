import { useState } from 'react'
import { Checkbox } from '../primitives/Checkbox'
import { Cluster, Stack } from '../primitives/Layout'
import { Input } from '../primitives/shell'
import { Tabs } from '../primitives/Tabs'
import { Text } from '../primitives/Text'
import { includedWords, type PermissionGroup, type PermissionNode } from './client'

// The permission editor (≈ ABP's permission management dialog): the modules' groups as tabs, a search over label and
// key, a parent/child tree of boxes, "Grant all permissions" and "Select all in this group". A key whose feature is
// off is not in `groups` at all (the server leaves it out). It edits a set of keys and says nothing about saving: the
// tab around it turns the change into the server's delta ({add, remove}).

export interface PermissionEditorProps {
  groups: PermissionGroup[]
  /** The keys given here (a role's keys; a person's direct keys): what the boxes change. */
  value: Set<string>
  onChange: (next: Set<string>) => void
  /** Keys that come from elsewhere (a person's roles): ticked and locked, with where they come from. */
  locked?: Map<string, string[]>
  /** A key is taken away only by someone holding it: a person's (R4) and a role's (it is taken from everyone holding
   *  the role, roles/access gap #1). Off: anyone who may edit takes any key away. */
  removeNeedsHeld?: boolean
  disabled?: boolean
  /** "Grant all permissions" and "Select all in this group" (default on). Off on a role's Advanced: all keys, whose
   *  changes go through the role screen's change bar one key at a time (role-management-ux.md UX round 2, M8). */
  bulk?: boolean
}

function index(groups: PermissionGroup[]) {
  const nodes = new Map<string, PermissionNode>()
  const walk = (ns: PermissionNode[]) => ns.forEach((n) => { nodes.set(n.key, n); walk(n.children) })
  groups.forEach((g) => walk(g.permissions))
  return nodes
}
const keysOf = (ns: PermissionNode[]): string[] => ns.flatMap((n) => [n.key, ...keysOf(n.children)])

function filtered(ns: PermissionNode[], q: string): PermissionNode[] {
  return ns.flatMap((n) => {
    const children = filtered(n.children, q)
    const hit = n.label.toLowerCase().includes(q) || n.key.toLowerCase().includes(q)
    return hit || children.length ? [{ ...n, children: hit ? n.children : children }] : []
  })
}

export function PermissionEditor({ groups, value, onChange, locked = new Map(), removeNeedsHeld = false, disabled = false, bulk = true }: PermissionEditorProps) {
  const [query, setQuery] = useState('')
  const nodes = index(groups)
  const canAdd = (k: string) => nodes.get(k)?.held === true && !locked.has(k)
  const canRemove = (k: string) => !removeNeedsHeld || nodes.get(k)?.held === true
  const on = (k: string) => value.has(k) || locked.has(k)

  const toggle = (n: PermissionNode, tick: boolean) => {
    const next = new Set(value)
    if (tick) {
      for (let k: string | null = n.key; k; k = nodes.get(k)?.parent ?? null) if (!on(k) && canAdd(k)) next.add(k)  // a child needs its parents
    } else {
      for (const k of [n.key, ...keysOf(n.children)]) if (next.has(k) && canRemove(k)) next.delete(k)  // and goes with them
    }
    onChange(next)
  }
  const setAll = (keys: string[], tick: boolean) => {
    const next = new Set(value)
    for (const k of keys) {
      if (tick && !on(k) && canAdd(k)) next.add(k)
      if (!tick && next.has(k) && canRemove(k)) next.delete(k)
    }
    onChange(next)
  }
  const allOn = (keys: string[]) => keys.filter((k) => canAdd(k) || value.has(k)).every(on) && keys.some(on)

  const tree = (ns: PermissionNode[], depth = 0) => (
    <Stack as="ul" gap={1} className={depth ? 'pl-6' : undefined}>
      {ns.map((n) => {
        const from = locked.get(n.key)
        const ticked = on(n.key)
        const fixed = disabled || (from !== undefined && !value.has(n.key)) || (ticked ? !canRemove(n.key) : !canAdd(n.key))
        return (
          <li key={n.key}>
            <Checkbox checked={ticked} disabled={fixed} onCheckedChange={(v) => toggle(n, v)}
              label={<>
                {n.label} <Text as="span" size="xs" tone="muted"><code>{n.key}</code></Text>
                {n.zones && <Text as="span" size="xs" tone="muted"> · only from {n.zones.join(' or ')}</Text>}
                {n.included_in?.length ? <Text as="span" size="xs" tone="muted"> · {includedWords(n.included_in)}
                  {n.included_in.some((b) => on(b.key)) && ' Held here through it.'}</Text> : null}
                {from && <Text as="span" size="xs" tone="muted"> · from {from.join(', ')}</Text>}
                {!n.held && !ticked && <Text as="span" size="xs" tone="muted"> · you do not hold it</Text>}
              </>} />
            {n.children.length > 0 && tree(n.children, depth + 1)}
          </li>
        )
      })}
    </Stack>
  )
  const all = [...nodes.keys()]
  const q = query.trim().toLowerCase()
  const shown = groups.map((g) => ({ ...g, permissions: q ? filtered(g.permissions, q) : g.permissions })).filter((g) => g.permissions.length)

  return (
    <Stack gap={3}>
      <Cluster gap={4} justify="between">
        {bulk ? <Checkbox checked={allOn(all)} disabled={disabled} onCheckedChange={(v) => setAll(all, v)} label="Grant all permissions" /> : <span />}
        <Input aria-label="Search permissions" placeholder="Search permissions" value={query} className="w-64"
          onChange={(e) => setQuery(e.target.value)} />
      </Cluster>
      {shown.length === 0 && <Text size="sm" tone="muted">No permission matches “{query}”.</Text>}
      {q
        ? shown.map((g) => (
          <Stack key={g.name} gap={1}>
            <Text weight="semibold" size="sm">{g.label}</Text>
            {tree(g.permissions)}
          </Stack>
        ))
        : shown.length > 0 && (
          <Tabs ariaLabel="Permission groups" defaultValue={shown[0].name}
            items={shown.map((g) => {
              const keys = keysOf(g.permissions)
              return {
                value: g.name, label: g.label, count: keys.filter(on).length,
                content: (
                  <Stack gap={2}>
                    {bulk && <Checkbox checked={allOn(keys)} disabled={disabled} onCheckedChange={(v) => setAll(keys, v)} label="Select all in this group" />}
                    {tree(g.permissions)}
                  </Stack>
                ),
              }
            })} />
        )}
    </Stack>
  )
}

/** The delta from `saved` to `draft`, as the server takes it. */
export function changesOf(saved: Set<string>, draft: Set<string>) {
  return { add: [...draft].filter((k) => !saved.has(k)).sort(), remove: [...saved].filter((k) => !draft.has(k)).sort() }
}
