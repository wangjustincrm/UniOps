import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import type { ColumnDef } from '../primitives/DataTable'
import { formatDateTime } from '../primitives/format'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { Select } from '../primitives/Select'
import { Text } from '../primitives/Text'
import type { QuerySpec } from '../resource/querySpec'
import { GrantHistory } from './GrantHistory'
import { IDENTITY_ERRORS, type IdentityClient, type UserRead, type UserRoleGrant } from './client'

const ACTIVE_ROLES: QuerySpec = { page: 1, pageSize: 200, sort: [{ field: 'label' }], filters: [{ field: 'active', op: 'eq', value: 'true' }] }
const OWN_ROLES_REASON = 'You cannot change your own roles; another administrator has to.'

/** A person's roles: the live ones (revoke), grant another, and every grant there ever was. On the person's own
 *  record (by /me) Grant and Revoke are shown disabled with the reason: the server refuses it anyway (user_role.self),
 *  and refuses a role whose keys the one granting does not all hold (user_role.escalation). */
export function UserRolesTab({ client, user }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'user_id'> }) {
  const userId = user.id
  const roles = useLookup(['identity', 'user-roles', userId], () => client.userRoles(userId))
  const choices = useLookup(['identity', 'roles', 'active'], () => client.roles.list(ACTIVE_ROLES))
  const me = useLookup(['identity', 'me'], client.me)
  const own = me.data !== undefined && me.data.user_id === user.user_id
  const [pick, setPick] = useState<string | null>(null)
  const held = new Set(roles.data?.live.map((g) => g.role_id))
  const options = (choices.data?.items ?? []).filter((r) => !held.has(r.id)).map((r) => ({ value: String(r.id), label: r.label }))
  const live: ColumnDef<UserRoleGrant, unknown>[] = [
    { id: 'role', header: 'Role', cell: ({ row }) => row.original.role_active ? row.original.role_label : `${row.original.role_label} (retired: grants nothing)` },
    { id: 'granted', header: 'Granted', cell: ({ row }) => `${formatDateTime(row.original.granted_at)} · ${row.original.granted_by_name}` },
    { id: 'revoke', header: '', meta: { card: 'badge' }, cell: ({ row }) => (
      <ActionButton size="sm" variant="secondary" permission="identity.users.roles" errorMessages={IDENTITY_ERRORS}
        disabled={own} disabledReason={OWN_ROLES_REASON}
        done="Revoked" onAction={() => client.revokeRole(userId, row.original.id)}>Revoke</ActionButton>
    ) },
  ]
  return (
    <QueryState q={roles}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Roles">
            <LocalTable<UserRoleGrant> ariaLabel="Roles" columns={live} rows={data.live} rowKey={(r) => r.id} emptyTitle="No roles: this person may do nothing" />
            <Cluster gap={2}>
              <Select aria-label="Role to grant" value={pick} placeholder="Grant a role…" className="w-64" options={options}
                disabled={own} onChange={(v) => setPick(v)} />
              <ActionButton size="sm" permission="identity.users.roles" disabled={own || pick === null}
                disabledReason={own ? OWN_ROLES_REASON : 'Pick a role first.'}
                errorMessages={IDENTITY_ERRORS} done="Granted"
                onAction={async () => { await client.grantRole(userId, Number(pick)); setPick(null) }}>Grant</ActionButton>
            </Cluster>
            <Text size="sm" tone="muted">
              {own ? 'These are your own roles: another administrator changes them.' : "A change counts on this person's next request."}
            </Text>
          </Section>
          <Section title="History">
            <GrantHistory<UserRoleGrant> label="Role history" rows={data.history}
              what={{ id: 'role', header: 'Role', cell: ({ row }) => row.original.role_label }} />
          </Section>
        </Stack>
      )}
    </QueryState>
  )
}
