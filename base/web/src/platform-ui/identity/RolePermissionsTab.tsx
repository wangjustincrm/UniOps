import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import { GrantHistory } from './GrantHistory'
import { PermissionEditor, changesOf } from './PermissionEditor'
import { IDENTITY_ERRORS, type IdentityClient, type PermissionGrant } from './client'

/** A role's permissions in the PermissionEditor; Save sends the change as a delta (a key kept keeps its grant, a key
 *  hidden because its feature is off is never touched). A key added must be one the person saving holds (R3). */
export function RolePermissionsTab({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const tree = useLookup(['identity', 'permission-tree'], client.permissionTree)
  const role = useLookup(['identity', 'role-permissions', roleId], () => client.rolePermissions(roleId))
  const canManage = useCan('identity.roles.manage')
  const [draft, setDraft] = useState<Set<string> | null>(null)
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
              {(groups) => <PermissionEditor groups={groups} value={keys} onChange={setDraft} disabled={!canManage || !data.role_active} />}
            </QueryState>
          </Section>
          <Section title="History">
            <GrantHistory<PermissionGrant> label="Permission history" rows={data.history}
              what={{ id: 'key', header: 'Permission', cell: ({ row }) => row.original.label ?? `${row.original.key} (no longer defined)` }} />
          </Section>
        </Stack>
      )}
    </QueryState>
  )
}
