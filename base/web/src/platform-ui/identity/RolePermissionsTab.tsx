import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { Cluster, Stack } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Text } from '../primitives/Text'
import { GrantHistory } from './GrantHistory'
import { PermissionEditor, changesOf } from './PermissionEditor'
import { IDENTITY_ERRORS, type IdentityClient, type PermissionGrant, type RolePermissions } from './client'

/** A role's permissions in the PermissionEditor; Save sends the change as a delta (a key kept keeps its grant, a key
 *  hidden because its feature is off is never touched). A key added must be one the person saving holds (R3). */
export function RolePermissionsTab({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const tree = useLookup(['identity', 'permission-tree'], client.permissionTree)
  const role = useLookup(['identity', 'role-permissions', roleId], () => client.rolePermissions(roleId))
  const canManage = useCan('identity.roles.manage')
  const [draft, setDraft] = useState<Set<string> | null>(null)
  const network = useLookup(['identity', 'network'], client.network)
  const saved = new Set(role.data?.keys ?? [])
  const keys = draft ?? saved
  const changes = changesOf(saved, keys)
  const changed = changes.add.length + changes.remove.length > 0
  return (
    <QueryState q={role}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Permissions" actions={
            <ActionButton size="sm" permission="identity.roles.manage" disabled={!changed || !data.role_active}
              disabledReason={data.role_active ? 'Nothing changed.' : 'A retired role is not changed.'}
              errorMessages={IDENTITY_ERRORS} done="Saved"
              onAction={async () => { await client.changeRolePermissions(roleId, changes); setDraft(null) }}>Save</ActionButton>}>
            {!data.role_active && <Text size="sm" tone="muted">Retired: these grants count for nothing and are kept as history.</Text>}
            <QueryState q={tree}>
              {(groups) => <PermissionEditor groups={groups} value={keys} onChange={setDraft} removeNeedsHeld disabled={!canManage || !data.role_active} />}
            </QueryState>
          </Section>
          <RoleZone client={client} role={data} zones={network.data?.zones ?? []} canManage={canManage} />
          <Section title="History">
            <GrantHistory<PermissionGrant> label="Permission history" rows={data.history}
              what={{ id: 'key', header: 'Permission', cell: ({ row }) => row.original.label ?? `${row.original.key} (no longer defined)` }} />
          </Section>
        </Stack>
      )}
    </QueryState>
  )
}

/** Where the role's keys count from (P1.1b §10): anywhere, or one network zone. Changing it needs every key of the
 *  role (R14: it widens or narrows what its holders may do). */
function RoleZone({ client, role, zones, canManage }: {
  client: IdentityClient; role: RolePermissions; zones: string[]; canManage: boolean
}) {
  const [draft, setDraft] = useState<string | null | undefined>(undefined)
  const zone = draft === undefined ? role.role_zone : draft
  const changed = zone !== role.role_zone
  if (zones.length === 0 && role.role_zone === null) {
    return <Section title="Network"><Text size="sm" tone="muted">No network zones are configured: this role counts from anywhere.</Text></Section>
  }
  return (
    <Section title="Network" actions={
      <ActionButton size="sm" permission="identity.roles.manage" disabled={!changed || !role.role_active}
        disabledReason={role.role_active ? 'Nothing changed.' : 'A retired role is not changed.'}
        errorMessages={IDENTITY_ERRORS} done="Saved"
        onAction={async () => { await client.changeRoleZone(role.role_id, zone ?? null); setDraft(undefined) }}>Save network</ActionButton>}>
      <Cluster gap={2}>
        <Text size="sm">Its permissions count from</Text>
        <Select aria-label="Counts from" value={zone} emptyLabel="Anywhere" className="w-56"
          disabled={!canManage || !role.role_active} onChange={(v) => setDraft(v)}
          options={[...new Set([...zones, ...(role.role_zone ? [role.role_zone] : [])])].map((z) => ({ value: z, label: `${z} only` }))} />
      </Cluster>
    </Section>
  )
}
