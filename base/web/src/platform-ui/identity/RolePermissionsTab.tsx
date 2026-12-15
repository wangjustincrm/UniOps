import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { Checkbox } from '../primitives/Checkbox'
import { Cluster, Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import { GrantHistory } from './GrantHistory'
import { IDENTITY_ERRORS, type IdentityClient, type PermissionGrant, type PermissionNode } from './client'

function Tree({ nodes, keys, onToggle, disabled, depth = 0 }: {
  nodes: PermissionNode[]; keys: Set<string>; onToggle: (k: string, on: boolean) => void; disabled: boolean; depth?: number
}) {
  return (
    <Stack as="ul" gap={1} className={depth ? 'pl-6' : undefined}>
      {nodes.map((n) => (
        <li key={n.key}>
          <Checkbox checked={keys.has(n.key)} disabled={disabled} onCheckedChange={(on) => onToggle(n.key, on)}
            label={<>{n.label} <Text as="span" size="xs" tone="muted"><code>{n.key}</code></Text></>} />
          {n.children.length > 0 && <Tree nodes={n.children} keys={keys} onToggle={onToggle} disabled={disabled} depth={depth + 1} />}
        </li>
      ))}
    </Stack>
  )
}

/** A role's permissions: the modules' definitions as a tree of boxes; Save adds and revokes grant rows (a key kept
 *  keeps its grant). A child key counts only with its parent, so ticking a child ticks its parents. A key added must be
 *  one the person saving holds: the server refuses it otherwise (role.permission_escalation), naming the keys. */
export function RolePermissionsTab({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const tree = useLookup(['identity', 'permission-tree'], client.permissionTree)
  const role = useLookup(['identity', 'role-permissions', roleId], () => client.rolePermissions(roleId))
  const canManage = useCan('identity.roles.manage')
  const [draft, setDraft] = useState<Set<string> | null>(null)
  const saved = new Set(role.data?.keys ?? [])
  const keys = draft ?? saved
  const parents = new Map<string, string | null>()
  const walk = (ns: PermissionNode[]) => ns.forEach((n) => { parents.set(n.key, n.parent); walk(n.children) })
  tree.data?.forEach((g) => walk(g.permissions))
  const toggle = (k: string, on: boolean) => {
    const next = new Set(keys)
    if (on) for (let p: string | null | undefined = k; p; p = parents.get(p)) next.add(p)
    else {
      next.delete(k)
      for (const [c] of parents) if ([...chain(c, parents)].includes(k)) next.delete(c)
    }
    setDraft(next)
  }
  const changed = draft !== null && (draft.size !== saved.size || [...draft].some((k) => !saved.has(k)))
  return (
    <QueryState q={role}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Permissions" actions={
            <Cluster gap={2}>
              <ActionButton size="sm" permission="identity.roles.manage" disabled={!changed || !data.role_active}
                disabledReason={data.role_active ? 'Nothing changed.' : 'A retired role is not changed.'}
                errorMessages={IDENTITY_ERRORS} done="Saved"
                onAction={async () => { await client.setRolePermissions(roleId, [...keys].sort()); setDraft(null) }}>Save</ActionButton>
            </Cluster>}>
            {!data.role_active && <Text size="sm" tone="muted">Retired: these grants count for nothing and are kept as history.</Text>}
            <QueryState q={tree}>
              {(groups) => (
                <Stack gap={3}>
                  {groups.map((g) => (
                    <Stack key={g.name} gap={1}>
                      <Text weight="semibold" size="sm">{g.label}</Text>
                      <Tree nodes={g.permissions} keys={keys} onToggle={toggle} disabled={!canManage || !data.role_active} />
                    </Stack>
                  ))}
                </Stack>
              )}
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

function* chain(k: string, parents: Map<string, string | null>): Generator<string> {
  for (let p = parents.get(k); p; p = parents.get(p)) yield p
}
