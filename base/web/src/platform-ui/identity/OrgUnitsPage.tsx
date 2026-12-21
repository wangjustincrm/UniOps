import { Building2 } from 'lucide-react'
import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { TreePage } from '../patterns/TreePage'
import { useLookup } from '../patterns/useRecord'
import type { ColumnDef } from '../primitives/DataTable'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import type { ComboOption } from '../primitives/Combobox'
import { Select } from '../primitives/Select'
import { Tabs } from '../primitives/Tabs'
import { Text } from '../primitives/Text'
import { Input } from '../primitives/shell'
import type { QuerySpec } from '../resource/querySpec'
import type { TreeNode } from '../resource/treeClient'
import { AccessScreen } from './AccessScreen'
import { GrantHistory } from './GrantHistory'
import { PersonPicker } from './PersonPicker'
import {
  IDENTITY_ERRORS, type IdentityClient, type OrgUnitMemberGrant, type OrgUnitRoleGrant, type OrgUnitRoles, type UnitAttributeType,
  type UnitAttributeValueRead,
} from './client'

const KINDS = { unit: { label: 'Organization unit', icon: <Building2 aria-hidden className="h-4 w-4" /> } }
const ACTIVE: QuerySpec = { page: 1, pageSize: 200, sort: [{ field: 'label' }], filters: [{ field: 'active', op: 'eq', value: 'true' }] }
const OWN_UNITS_REASON = 'You cannot change your own organization units; another administrator has to.'

/** Organization units (≈ ABP's): a tree of units, each with its members (a member may be its manager), its roles and
 *  its attributes (a region, …: what "My unit's region" reads). A member holds the roles of their unit and of every
 *  unit above it. Adding or removing a member, a unit's role, moving or archiving a unit is
 *  refused by the server unless you hold every permission it gives or takes (and never on your own memberships). */
export function OrgUnitsPage({ client }: { client: IdentityClient }) {
  const canWrite = useCan('identity.org_units.manage')
  return (
    <TreePage title="Organization units" client={client.orgUnits} kinds={KINDS} canWrite={canWrite}
      hint="A member holds the roles of their unit and of every unit above it."
      nodeDetail={(node) => <OrgUnitDetail key={node.id} client={client} node={node} />} />
  )
}

function OrgUnitDetail({ client, node }: { client: IdentityClient; node: TreeNode }) {
  const members = useLookup(['identity', 'org-unit-members', node.id], () => client.orgUnitMembers(node.id))
  const roles = useLookup(['identity', 'org-unit-roles', node.id], () => client.orgUnitRoles(node.id))
  const types = useLookup(['identity', 'unit-attributes'], client.unitAttributeTypes)
  return (
    <Tabs ariaLabel={`${node.name ?? 'Unit'}: members and roles`} defaultValue="members" items={[
      { value: 'members', label: 'Members', count: members.data?.live.length,
        content: <QueryState q={members}>{(d) => <Members client={client} unitId={node.id} live={d.live} history={d.history} active={d.org_unit_active} />}</QueryState> },
      { value: 'roles', label: 'Roles', count: roles.data?.live.length,
        content: <QueryState q={roles}>{(d) => <Roles client={client} unitId={node.id} data={d} />}</QueryState> },
      ...((types.data?.length ?? 0) > 0 ? [{ value: 'attributes', label: 'Attributes',
        content: <Attributes client={client} unitId={node.id} types={types.data ?? []} /> }] : []),
      { value: 'access', label: 'Access', content: <AccessScreen client={client} owner="org_unit" ownerId={node.id} /> },
    ]} />
  )
}

function Members({ client, unitId, live, history, active }: {
  client: IdentityClient; unitId: number; live: OrgUnitMemberGrant[]; history: OrgUnitMemberGrant[]; active: boolean
}) {
  const me = useLookup(['identity', 'me'], client.me)
  // Who I am among the people (their id): found by my name, so it holds however many people there are. Not found: the
  // server still refuses one's own row, with the same words.
  const mine = useLookup(me.data ? ['identity', 'users', 'me', me.data.user_id] : null, async () =>
    (await client.users.list({ page: 1, pageSize: 50, search: me.data!.name })).items.find((p) => p.user_id === me.data!.user_id)?.id ?? null)
  const [pick, setPick] = useState<ComboOption | null>(null)
  const ownRow = (userId: number) => mine.data != null && userId === mine.data
  const inIt = new Set(live.map((g) => g.user_id))
  const own = pick !== null && ownRow(Number(pick.value))
  const columns: ColumnDef<OrgUnitMemberGrant, unknown>[] = [
    { id: 'who', header: 'Member', cell: ({ row }) => `${row.original.user_name} (${row.original.user_login})${row.original.manager ? ' · Manager' : ''}` },
    { id: 'manager', header: '', meta: { card: 'badge' }, cell: ({ row }) => active || row.original.manager ? (
      <ActionButton size="sm" variant="secondary" permission="identity.org_units.members" errorMessages={IDENTITY_ERRORS}
        disabled={ownRow(row.original.user_id)} disabledReason={OWN_UNITS_REASON}
        title={row.original.manager ? undefined : 'A manager sees what rules give "my team": the people and units they manage, and those below.'}
        done={row.original.manager ? 'No longer manager' : 'Made manager'}
        onAction={() => client.setOrgUnitManager(unitId, row.original.id, !row.original.manager)}>
        {row.original.manager ? 'End manager' : 'Make manager'}
      </ActionButton>
    ) : null },
    { id: 'remove', header: '', meta: { card: 'badge' }, cell: ({ row }) => (
      <ActionButton size="sm" variant="secondary" permission="identity.org_units.members" errorMessages={IDENTITY_ERRORS}
        disabled={ownRow(row.original.user_id)} disabledReason={OWN_UNITS_REASON}
        done="Removed" onAction={() => client.removeOrgUnitMember(unitId, row.original.id)}>Remove</ActionButton>
    ) },
  ]
  return (
    <Stack gap={3}>
      <LocalTable<OrgUnitMemberGrant> ariaLabel="Members" columns={columns} rows={live} rowKey={(r) => r.id} emptyTitle="No members" />
      {active && live.length > 0 && (
        <Text size="xs" tone="muted">A manager sees their team&apos;s records through &quot;My team&quot; rules.</Text>
      )}
      {active && (
        <Cluster gap={2}>
          <PersonPicker client={client} label="Person to add" placeholder="Add a person…" value={pick} onChange={setPick} exclude={(id) => inIt.has(id)} />
          <ActionButton size="sm" permission="identity.org_units.members" disabled={pick === null || own}
            disabledReason={own ? OWN_UNITS_REASON : 'Pick a person first.'} errorMessages={IDENTITY_ERRORS} done="Added"
            onAction={async () => { await client.addOrgUnitMember(unitId, Number(pick!.value)); setPick(null) }}>Add</ActionButton>
        </Cluster>
      )}
      <GrantHistory<OrgUnitMemberGrant> label="Member history" rows={history}
        what={{ id: 'who', header: 'Member', cell: ({ row }) => row.original.user_name }} />
    </Stack>
  )
}

const zoneNote = (zone: string | null) => (zone ? ` (${zone} only)` : '')

function Roles({ client, unitId, data }: { client: IdentityClient; unitId: number; data: OrgUnitRoles }) {
  const choices = useLookup(['identity', 'roles', 'active'], () => client.roles.list(ACTIVE))
  const [pick, setPick] = useState<string | null>(null)
  const has = new Set(data.live.map((g) => g.role_id))
  const options = (choices.data?.items ?? []).filter((r) => !has.has(r.id)).map((r) => ({ value: String(r.id), label: r.label }))
  const columns: ColumnDef<OrgUnitRoleGrant, unknown>[] = [
    { id: 'role', header: 'Role', cell: ({ row }) => `${row.original.role_label}${zoneNote(row.original.role_zone)}${row.original.role_active ? '' : ' (retired: gives nothing)'}` },
    { id: 'remove', header: '', meta: { card: 'badge' }, cell: ({ row }) => (
      <ActionButton size="sm" variant="secondary" permission="identity.org_units.manage" errorMessages={IDENTITY_ERRORS}
        done="Removed" onAction={() => client.removeOrgUnitRole(unitId, row.original.id)}>Remove</ActionButton>
    ) },
  ]
  return (
    <Stack gap={3}>
      <LocalTable<OrgUnitRoleGrant> ariaLabel="Roles of this unit" columns={columns} rows={data.live} rowKey={(r) => r.id} emptyTitle="No roles of its own" />
      {data.inherited.length > 0 && (
        <Text size="sm" tone="muted">
          Also, from the units above: {data.inherited.map((i) => `${i.role_label}${zoneNote(i.role_zone)} (from ${i.org_unit_name})`).join(', ')}.
        </Text>
      )}
      {data.org_unit_active && (
        <Cluster gap={2}>
          <Select aria-label="Role to give the unit" value={pick} placeholder="Give a role…" className="w-64" options={options} onChange={setPick} />
          <ActionButton size="sm" permission="identity.org_units.manage" disabled={pick === null} disabledReason="Pick a role first."
            errorMessages={IDENTITY_ERRORS} done="Given"
            onAction={async () => { await client.addOrgUnitRole(unitId, Number(pick)); setPick(null) }}>Give</ActionButton>
        </Cluster>
      )}
      <GrantHistory<OrgUnitRoleGrant> label="Role history" rows={data.history}
        what={{ id: 'role', header: 'Role', cell: ({ row }) => row.original.role_label }} />
    </Stack>
  )
}

/** A unit's typed attributes: each its own value, or the nearest unit above's (said), set or cleared here. */
function Attributes({ client, unitId, types }: { client: IdentityClient; unitId: number; types: UnitAttributeType[] }) {
  const q = useLookup(['identity', 'org-unit-attributes', unitId], () => client.orgUnitAttributes(unitId))
  return (
    <QueryState q={q}>{(d) => (
      <Stack gap={3}>
        {types.map((t) => {
          const v = d.values.find((x) => x.name === t.name)
          return <AttributeRow key={`${t.name}-${v?.value ?? ''}`} client={client} unitId={unitId} type={t} value={v} active={d.org_unit_active} />
        })}
        <Text size="sm" tone="muted">A unit without its own value takes the nearest unit above's. Rules may read it as “{types[0]?.variable_label}”.</Text>
      </Stack>
    )}</QueryState>
  )
}

function AttributeRow({ client, unitId, type, value, active }: {
  client: IdentityClient; unitId: number; type: UnitAttributeType; value?: UnitAttributeValueRead; active: boolean
}) {
  const own = value?.own ? value.value : null
  const [pick, setPick] = useState<string | null>(own == null ? null : String(own))
  const send = type.kind === 'tree' && pick != null ? Number(pick) : pick || null
  const shown = value?.value_label ?? 'not set'
  return (
    <Stack gap={1}>
      <Text size="sm" weight="medium">{type.label}: {shown}{value?.from ? ` (from ${value.from.name ?? 'a unit above'})` : ''}</Text>
      {active && (
        <Cluster gap={2}>
          {type.kind === 'text'
            ? <Input aria-label={type.label} className="w-64" maxLength={255} value={pick ?? ''} onChange={(e) => setPick(e.target.value)} />
            : <Select aria-label={type.label} value={pick} placeholder={`Choose a ${type.label.toLowerCase()}…`} className="w-64"
                options={type.choices.map((c) => ({ value: String(c.value), label: `${'\u00a0\u00a0'.repeat(c.depth ?? 0)}${c.label}` }))} onChange={setPick} />}
          <ActionButton size="sm" permission="identity.org_units.manage" errorMessages={IDENTITY_ERRORS} done="Saved"
            disabled={(send ?? null) === (own ?? null)} disabledReason="Nothing changed."
            onAction={() => client.setOrgUnitAttribute(unitId, type.name, send)}>Save</ActionButton>
          {value?.own && (
            <ActionButton size="sm" variant="secondary" permission="identity.org_units.manage" errorMessages={IDENTITY_ERRORS} done="Cleared"
              onAction={() => client.setOrgUnitAttribute(unitId, type.name, null)}>Clear</ActionButton>
          )}
        </Cluster>
      )}
    </Stack>
  )
}
