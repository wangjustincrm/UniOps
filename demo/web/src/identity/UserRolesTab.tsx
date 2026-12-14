import { useState } from 'react'
import { ActionButton, Cluster, LocalTable, QueryState, Section, Select, Stack, Text, formatDateTime, useLookup, type ColumnDef, type QuerySpec } from '@uniops/base-ui'
import { GrantHistory } from './GrantHistory'
import { IDENTITY_ERRORS, identityApi, rolesClient, type UserRoleGrant } from './identityApi'

const ACTIVE_ROLES: QuerySpec = { page: 1, pageSize: 200, sort: [{ field: 'label' }], filters: [{ field: 'active', op: 'eq', value: 'true' }] }

/** A person's roles: the live ones (revoke), grant another, and every grant there ever was. */
export function UserRolesTab({ userId }: { userId: number }) {
  const roles = useLookup(['identity', 'user-roles', userId], () => identityApi.userRoles(userId))
  const choices = useLookup(['identity', 'roles', 'active'], () => rolesClient.list(ACTIVE_ROLES))
  const [pick, setPick] = useState<string | null>(null)
  const held = new Set(roles.data?.live.map((g) => g.role_id))
  const options = (choices.data?.items ?? []).filter((r) => !held.has(r.id)).map((r) => ({ value: String(r.id), label: r.label }))
  const live: ColumnDef<UserRoleGrant, unknown>[] = [
    { id: 'role', header: 'Role', cell: ({ row }) => row.original.role_active ? row.original.role_label : `${row.original.role_label} (retired: grants nothing)` },
    { id: 'granted', header: 'Granted', cell: ({ row }) => `${formatDateTime(row.original.granted_at)} · ${row.original.granted_by_name}` },
    { id: 'revoke', header: '', cell: ({ row }) => (
      <ActionButton size="sm" variant="secondary" permission="identity.users.roles" errorMessages={IDENTITY_ERRORS}
        done="Revoked" onAction={() => identityApi.revokeRole(userId, row.original.id)}>Revoke</ActionButton>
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
                onChange={(v) => setPick(v)} />
              <ActionButton size="sm" permission="identity.users.roles" disabled={pick === null} disabledReason="Pick a role first."
                errorMessages={IDENTITY_ERRORS} done="Granted"
                onAction={async () => { await identityApi.grantRole(userId, Number(pick)); setPick(null) }}>Grant</ActionButton>
            </Cluster>
            <Text size="sm" tone="muted">A change counts on this person's next request.</Text>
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
