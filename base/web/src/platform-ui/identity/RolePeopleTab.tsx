import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { QueryState } from '../patterns/QueryState'
import { useLookup } from '../patterns/useRecord'
import { Checkbox } from '../primitives/Checkbox'
import type { ComboOption } from '../primitives/Combobox'
import type { ColumnDef } from '../primitives/DataTable'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { Text } from '../primitives/Text'
import { Button } from '../primitives/shell'
import { IDENTITY_ERRORS, type Holder, type IdentityClient, type PeopleChanged } from './client'
import { PersonPicker } from './PersonPicker'
import type { NoticeInput } from '../patterns/notices'

/** How one holds the role: given to them, and/or through a unit (or one below it). */
export function heldHow(h: Holder): string {
  const units = h.via.map((v) => (v.member_of ? `${v.org_unit_name} (as a member of ${v.member_of})` : v.org_unit_name))
  return [h.direct ? 'Given directly' : '', units.length ? `Through ${units.join(', ')}` : ''].filter(Boolean).join(' · ')
}

/** What a change of several people did, in words: who got it, and each one refused with why (a single grant's words). */
export function peopleText(out: PeopleChanged, verb: string, names: Map<number, string>): string {
  const refused = out.results.filter((r) => r.status === 'refused')
    .map((r) => `${names.get(r.user_id) ?? `#${r.user_id}`}: ${r.message ?? r.code ?? 'refused'}`)
  return [`${out.counts.done} ${verb}`, refused.length ? `${refused.length} not (${refused.join('; ')})` : ''].filter(Boolean).join(' · ')
}

/** The status row's notice: a warning when anyone was refused. */
const peopleNotice = (out: PeopleChanged, verb: string, names: Map<number, string>): NoticeInput =>
  ({ tone: out.counts.refused ? 'warning' : 'success', text: peopleText(out, verb, names) })

/** A role's People (security review #6): who holds it, given directly or through a unit; several people given it or
 *  taken off it at once (identity.users.roles), each person through the single grant's own checks, so one refused
 *  person is said and the others go on. Only a direct grant is taken off here: a unit's is changed on the unit. */
export function RolePeopleTab({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const holders = useLookup(['identity', 'holders', 'role', roleId], () => client.holders('role', roleId))
  const [picked, setPicked] = useState<ComboOption[]>([])
  const [chosen, setChosen] = useState<Set<number>>(new Set())
  const toggle = (id: number) => setChosen((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n })
  return (
    <QueryState q={holders}>{(people) => {
      const names = new Map<number, string>([...people.map((p) => [p.id, p.display_name] as const),
        ...picked.map((p) => [Number(p.value), p.label] as const)])
      const has = new Set(people.filter((p) => p.direct).map((p) => p.id))
      const columns: ColumnDef<Holder, unknown>[] = [
        { id: 'pick', header: '', meta: { card: 'badge' }, cell: ({ row }) => (row.original.direct ? (
          <Checkbox aria-label={`Choose ${row.original.display_name}`} checked={chosen.has(row.original.id)}
            onCheckedChange={() => toggle(row.original.id)} />) : null) },
        { accessorKey: 'display_name', header: 'Person', cell: ({ row }) => `${row.original.display_name} (${row.original.login})${row.original.active ? '' : ' · Inactive'}` },
        { id: 'how', header: 'How', cell: ({ row }) => <Text wrap="words">{heldHow(row.original)}</Text> },
      ]
      return (
        <Stack gap={3}>
          <LocalTable<Holder> ariaLabel="People" columns={columns} rows={people} rowKey={(r) => r.id} sortable={['display_name']}
            emptyTitle="Nobody holds this role yet" />
          <Cluster gap={2}>
            <ActionButton size="sm" variant="secondary" permission="identity.users.roles" errorMessages={IDENTITY_ERRORS}
              disabled={chosen.size === 0} disabledReason="Choose people given the role directly first."
              done={(out) => peopleNotice(out as PeopleChanged, 'taken off the role', names)}
              onAction={async () => { const out = await client.removeRolePeople(roleId, [...chosen]); setChosen(new Set()); return out }}>
              {`Take off the role${chosen.size ? ` (${chosen.size})` : ''}`}
            </ActionButton>
          </Cluster>
          <Stack gap={1}>
            <Cluster gap={2}>
              <PersonPicker client={client} label="Person to give the role" placeholder="Add a person…" value={null}
                onChange={(p) => { if (p && !picked.some((x) => x.value === p.value)) setPicked([...picked, p]) }}
                exclude={(id) => has.has(id) || picked.some((x) => Number(x.value) === id)} />
              <ActionButton size="sm" permission="identity.users.roles" errorMessages={IDENTITY_ERRORS}
                disabled={picked.length === 0} disabledReason="Add people first."
                done={(out) => peopleNotice(out as PeopleChanged, 'given the role', names)}
                onAction={async () => { const out = await client.addRolePeople(roleId, picked.map((p) => Number(p.value))); setPicked([]); return out }}>
                {`Give the role${picked.length ? ` (${picked.length})` : ''}`}
              </ActionButton>
            </Cluster>
            {picked.length > 0 && (
              <Cluster gap={1} aria-label="People to give the role">
                {picked.map((p) => (
                  <Button key={p.value} type="button" size="sm" variant="secondary" aria-label={`Leave ${p.label} out`}
                    onClick={() => setPicked(picked.filter((x) => x.value !== p.value))}>{`${p.label} ×`}</Button>
                ))}
              </Cluster>
            )}
          </Stack>
        </Stack>
      )
    }}</QueryState>
  )
}
