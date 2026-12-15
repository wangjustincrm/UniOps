import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import type { ColumnDef } from '../primitives/DataTable'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { Select } from '../primitives/Select'
import { Text } from '../primitives/Text'
import { pathText } from '../resource/treeClient'
import { GrantHistory } from './GrantHistory'
import { IDENTITY_ERRORS, type IdentityClient, type OrgUnitMemberGrant, type UserRead } from './client'

const OWN = 'You cannot change your own organization units; another administrator has to.'

/** A person's organization units: the live ones (leave), join another, and every membership there was. A member holds
 *  the roles of the unit and of the units above it. On the person's own record (by /me) Join and Leave are disabled
 *  with the reason (the server refuses too: org_unit.self). */
export function UserOrgUnitsTab({ client, user }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'user_id'> }) {
  const units = useLookup(['identity', 'user-org-units', user.id], () => client.userOrgUnits(user.id))
  const all = useLookup(['identity', 'org-units', 'all'], () => client.orgUnits.search('', { limit: 100 }))
  const me = useLookup(['identity', 'me'], client.me)
  const own = me.data !== undefined && me.data.user_id === user.user_id
  const [pick, setPick] = useState<string | null>(null)
  const inIt = new Set(units.data?.live.map((g) => g.org_unit_id))
  const options = (all.data ?? []).filter((u) => u.active !== false && !inIt.has(u.id))
    .map((u) => ({ value: String(u.id), label: pathText(u.path) }))
  const columns: ColumnDef<OrgUnitMemberGrant, unknown>[] = [
    { id: 'unit', header: 'Unit', cell: ({ row }) => `${row.original.org_unit_path}${row.original.org_unit_active ? '' : ' (archived: gives nothing)'}` },
    { id: 'leave', header: '', meta: { card: 'badge' }, cell: ({ row }) => (
      <ActionButton size="sm" variant="secondary" permission="identity.org_units.members" errorMessages={IDENTITY_ERRORS}
        disabled={own} disabledReason={OWN} done="Removed"
        onAction={() => client.leaveOrgUnit(user.id, row.original.id)}>Remove</ActionButton>
    ) },
  ]
  return (
    <QueryState q={units}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Organization units">
            <LocalTable<OrgUnitMemberGrant> ariaLabel="Organization units" columns={columns} rows={data.live} rowKey={(r) => r.id}
              emptyTitle="In no organization unit" />
            <Cluster gap={2}>
              <Select aria-label="Unit to join" value={pick} placeholder="Add to a unit…" className="w-72" options={options}
                disabled={own} onChange={setPick} />
              <ActionButton size="sm" permission="identity.org_units.members" disabled={own || pick === null}
                disabledReason={own ? OWN : 'Pick a unit first.'} errorMessages={IDENTITY_ERRORS} done="Added"
                onAction={async () => { await client.joinOrgUnit(user.id, Number(pick)); setPick(null) }}>Add</ActionButton>
            </Cluster>
            <Text size="sm" tone="muted">
              {own ? 'These are your own units: another administrator changes them.' : 'A member holds the roles of the unit and of every unit above it.'}
            </Text>
          </Section>
          <Section title="History">
            <GrantHistory<OrgUnitMemberGrant> label="Unit history" rows={data.history}
              what={{ id: 'unit', header: 'Unit', cell: ({ row }) => row.original.org_unit_path }} />
          </Section>
        </Stack>
      )}
    </QueryState>
  )
}
