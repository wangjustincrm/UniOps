import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useCan } from '../patterns/permissions'
import { useLookup } from '../patterns/useRecord'
import { Callout } from '../primitives/Callout'
import { Cluster, Stack } from '../primitives/Layout'
import { RadioList } from '../primitives/RadioList'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import type { IdentityClient, UnheldKey } from './client'
import { STARTING_SET_WORDS } from './StartingSetPanel'
import { ReasonDialog } from './UserSignInTab'

export const UNHELD_KEY = ['identity', 'unheld'] as const
/** Why a key nobody holds has no button (docs/design/permission-keys.md §4). */
export const ONLY_A_RELEASE = 'Only a release can give this: nobody holds it, and you can give only what you hold.'

const where = (k: UnheldKey) => [k.group_label, k.parent_label].filter(Boolean).join(' › ')

/** Roles' bands (permission-keys.md §4): what a release added and nobody has been given yet — keys nobody holds,
 *  roles nobody has — worked out from the code and the grants (never stored). For whoever manages roles; nothing to
 *  say, nothing shown. */
export function UnheldNotice({ client }: { client: IdentityClient }) {
  const may = useCan('identity.roles.manage')
  const q = useLookup(may ? [...UNHELD_KEY] : null, client.unheld, { errors: 'inline' })
  const keys = q.data?.keys ?? []
  const roles = q.data?.roles ?? []
  if (!may || (keys.length === 0 && roles.length === 0)) return null
  return (
    <Stack gap={2}>
      {keys.length > 0 && <KeysBand client={client} keys={keys} />}
      {roles.length > 0 && (
        <Callout tone="info" label="Roles nobody has yet" title={`Roles nobody has yet (${roles.length})`}>
          <Stack gap={2}>
            <Text size="sm">No active person has these roles, given to them or through a unit. Give a role to a person on
              Users (the person's Roles tab), or to a unit on Organization units.</Text>
            <ul aria-label="Roles nobody has" className="flex flex-col gap-1 text-sm">
              {roles.map((r) => <li key={r.id} data-role={r.key}><span className="font-medium text-neutral-800">{r.label}</span>
                <span className="text-neutral-600"> — {r.key}{r.is_default ? ', Default (every new user gets it)' : ''}</span></li>)}
            </ul>
          </Stack>
        </Callout>
      )}
    </Stack>
  )
}

function KeysBand({ client, keys }: { client: IdentityClient; keys: UnheldKey[] }) {
  const [giving, setGiving] = useState<UnheldKey | null>(null)
  return (
    <Callout tone="info" label="New permissions nobody holds yet"
      title={`New permissions nobody holds yet (${keys.length})`}>
      <Stack gap={2}>
        <Text size="sm">A release added these, and no role or person has them.</Text>
        <ul aria-label="Permissions nobody holds" className="flex flex-col gap-2 text-sm">
          {keys.map((k) => (
            <li key={k.key} data-key={k.key} className="flex flex-col gap-1">
              <span><span className="font-medium text-neutral-800">{k.label}</span>
                {where(k) && <span className="text-neutral-600"> — {where(k)}</span>}</span>
              {k.offer?.length
                ? <Cluster gap={2}><Text size="sm" tone="muted">In the starting set of {k.offer.map((r) => r.label).join(', ')}.</Text>
                    <Button type="button" variant="secondary" size="sm" onClick={() => setGiving(k)}>Give to a role…</Button></Cluster>
                : <Text size="sm" tone="muted">{ONLY_A_RELEASE}</Text>}
            </li>
          ))}
        </ul>
      </Stack>
      {giving && <GiveDialog client={client} k={giving} onClose={() => setGiving(null)} />}
    </Callout>
  )
}

/** "Give to a role…": applies the chosen role's starting set for this one key (identity/starting_set.py). */
function GiveDialog({ client, k, onClose }: { client: IdentityClient; k: UnheldKey; onClose: () => void }) {
  const offer = k.offer ?? []
  const [role, setRole] = useState<string>(String(offer[0]?.id ?? ''))
  const qc = useQueryClient()
  const chosen = offer.find((r) => String(r.id) === role)
  return (
    <ReasonDialog title={`Give “${k.label}” to a role`} permission="identity.roles.manage" action="Give"
      description={`Only the roles whose starting set has it are offered. ${STARTING_SET_WORDS}`}
      done={`Given to ${chosen?.label ?? 'the role'}.`}
      onDone={async (reason) => {
        const out = await client.applyStartingSet(Number(role), { reason, keys: [k.key] })
        await qc.invalidateQueries({ queryKey: ['identity'] })
        return out
      }}
      onClose={onClose}>
      <RadioList label="Role" value={role} onChange={setRole}
        options={offer.map((r) => ({ value: String(r.id), label: r.label, note: r.key }))} />
    </ReasonDialog>
  )
}
