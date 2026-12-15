import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { Cluster, Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import { GrantHistory } from './GrantHistory'
import { PermissionEditor, changesOf } from './PermissionEditor'
import { IDENTITY_ERRORS, type IdentityClient, type PermissionGrant, type UserRead } from './client'

const OWN = 'You cannot change your own permissions; another administrator has to.'

/** A person's permissions (≈ ABP's user permission dialog): the keys their roles give are ticked and locked, with the
 *  role named; the boxes change the keys given to the person directly. Reset to role permissions takes every direct key
 *  back. Giving or taking a key needs holding it (R4); never on your own record (R1, by /me — the server refuses too). */
export function UserPermissionsTab({ client, user }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'user_id'> }) {
  const tree = useLookup(['identity', 'permission-tree'], client.permissionTree)
  const perms = useLookup(['identity', 'user-permissions', user.id], () => client.userPermissions(user.id))
  const me = useLookup(['identity', 'me'], client.me)
  const own = me.data !== undefined && me.data.user_id === user.user_id
  const canChange = useCan('identity.users.permissions')
  const [draft, setDraft] = useState<Set<string> | null>(null)
  const saved = new Set((perms.data?.keys ?? []).filter((k) => k.direct_grant_id !== null).map((k) => k.key))
  const locked = new Map((perms.data?.keys ?? []).flatMap((k) => {
    const roles = k.sources.filter((s) => s.kind !== 'direct').map((s) => {
      const role = `${s.role_label ?? `role #${s.role_id}`}${s.role_zone ? ` (${s.role_zone} only)` : ''}`
      return s.kind === 'org_unit' ? `${s.org_unit_name ?? 'a unit'} → ${role}` : role  // through a unit: "North → Clerk"
    })
    return roles.length ? [[k.key, roles] as const] : []
  }))
  const keys = draft ?? saved
  const changes = changesOf(saved, keys)
  const changed = changes.add.length + changes.remove.length > 0
  return (
    <QueryState q={perms}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Permissions" actions={
            <Cluster gap={2}>
              <ActionButton size="sm" variant="secondary" permission="identity.users.permissions" errorMessages={IDENTITY_ERRORS}
                disabled={own || saved.size === 0} disabledReason={own ? OWN : 'Nothing is given directly.'} done="Reset"
                onAction={async () => { await client.resetUserPermissions(user.id); setDraft(null) }}>Reset to role permissions</ActionButton>
              <ActionButton size="sm" permission="identity.users.permissions" errorMessages={IDENTITY_ERRORS} done="Saved"
                disabled={own || !changed} disabledReason={own ? OWN : 'Nothing changed.'}
                onAction={async () => { await client.changeUserPermissions(user.id, changes); setDraft(null) }}>Save</ActionButton>
            </Cluster>}>
            {own && <Text size="sm" tone="muted">These are your own permissions: another administrator changes them.</Text>}
            {!data.user_active && <Text size="sm" tone="muted">Deactivated: this person holds nothing.</Text>}
            <QueryState q={tree}>
              {(groups) => <PermissionEditor groups={groups} value={keys} onChange={setDraft} locked={locked} removeNeedsHeld
                disabled={own || !canChange} />}
            </QueryState>
          </Section>
          <Section title="Given directly: history">
            <GrantHistory<PermissionGrant> label="Direct permission history" rows={data.history}
              what={{ id: 'key', header: 'Permission', cell: ({ row }) => row.original.label ?? `${row.original.key} (no longer defined)` }} />
          </Section>
        </Stack>
      )}
    </QueryState>
  )
}
