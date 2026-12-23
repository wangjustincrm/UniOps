import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { useLookup } from '../patterns/useRecord'
import { Callout } from '../primitives/Callout'
import { Cluster, Stack } from '../primitives/Layout'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import type { IdentityClient } from './client'
import { ReasonDialog } from './UserSignInTab'

export const STARTING_SET_KEY = (roleId: number) => ['identity', 'starting-set', roleId] as const

/** Words both "Apply the starting set" and "Give to a role…" say before the reason (permission-keys.md §4). */
export const STARTING_SET_WORDS = 'The code declares these for the role, so you may give them even if you do not hold '
  + 'them. Nothing else is given, and the change is audited and shows in the Security tab.'

/** Above a role's Access tab, for whoever manages roles: the keys the code declares for this role (its starting set)
 *  and the role does not have yet, as after a release. "Apply the starting set" gives them, with one reason. "Not for
 *  this role" only hides the list until the next visit: nothing is stored, and it comes back while the role lacks
 *  them. */
export function StartingSetPanel({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const may = useCan('identity.roles.manage')
  const q = useLookup(may ? [...STARTING_SET_KEY(roleId)] : null, () => client.startingSet(roleId), { errors: 'inline' })
  const qc = useQueryClient()
  const [asking, setAsking] = useState(false)
  const [hidden, setHidden] = useState(false)
  const missing = q.data?.missing ?? []
  if (!may || missing.length === 0) return null
  if (hidden) {
    return (
      <Cluster gap={2}>
        <Text size="sm" tone="muted">The starting set is hidden until your next visit. It comes back while the role lacks these permissions.</Text>
        <Button type="button" variant="ghost" size="sm" onClick={() => setHidden(false)}>Show it</Button>
      </Cluster>
    )
  }
  const n = missing.length
  return (
    <Callout tone="info" label="Starting set" title={`The starting set also has ${n} permission${n === 1 ? '' : 's'} this role lacks`}>
      <Stack gap={2}>
        <Text size="sm">A release added {n === 1 ? 'it' : 'them'} to what the code declares for this role.</Text>
        <ul aria-label="Missing from the starting set" className="flex flex-col gap-1 text-sm">
          {missing.map((k) => <li key={k.key} data-key={k.key}><span className="font-medium text-neutral-800">{k.label}</span>
            <span className="text-neutral-600"> — {k.key}</span></li>)}
        </ul>
        <Cluster gap={2}>
          <ActionButton size="sm" permission="identity.roles.manage" onAction={() => setAsking(true)}>Apply the starting set</ActionButton>
          <Button type="button" variant="ghost" size="sm" onClick={() => setHidden(true)}>Not for this role (until your next visit)</Button>
        </Cluster>
      </Stack>
      {asking && (
        <ReasonDialog title="Apply the starting set" permission="identity.roles.manage" action="Apply"
          description={`Gives this role ${missing.map((k) => `“${k.label}”`).join(', ')}. ${STARTING_SET_WORDS}`}
          done={`Applied: the role has ${n === 1 ? 'it' : 'them'} now.`}
          onDone={async (reason) => {
            const out = await client.applyStartingSet(roleId, { reason, base_version: q.data?.version })
            await qc.invalidateQueries({ queryKey: ['identity'] })
            return out
          }}
          onClose={() => setAsking(false)} />
      )}
    </Callout>
  )
}
