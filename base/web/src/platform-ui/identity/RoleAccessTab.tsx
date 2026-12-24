import { useState } from 'react'
import { QueryState } from '../patterns/QueryState'
import { useLookup } from '../patterns/useRecord'
import { Button } from '../primitives/shell'
import { Text } from '../primitives/Text'
import { Stack } from '../primitives/Layout'
import { AccessScreen } from './AccessScreen'
import type { AccessRead, IdentityClient } from './client'
import { isGiven, type Draft, type KeyInfo } from './accessModel'
import { PermissionEditor } from './PermissionEditor'
import { StartingSetPanel } from './StartingSetPanel'

/** A role's Access tab: the matrix (AccessScreen). "Advanced: all keys" shows every key as the modules define them
 *  (the permission tree) instead of the matrix, on the same screen: its ticks go into the same unsaved changes, saved
 *  with the same one reason (no Save of its own, no "Grant all permissions"). */
export function RoleAccessTab({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const [advanced, setAdvanced] = useState(false)
  const link = (
    <Button type="button" variant="ghost" size="sm" onClick={() => setAdvanced((a) => !a)}>
      {advanced ? 'Back to the matrix' : 'Advanced: all keys'}
    </Button>
  )
  return (
    <Stack gap={3}>
      <StartingSetPanel client={client} roleId={roleId} />
      <AccessScreen client={client} owner="role" ownerId={roleId}
        slots={{ toolbar: () => link, replace: advanced ? (ctx) => <AllKeys client={client} {...ctx} /> : undefined }} />
    </Stack>
  )
}

/** Every key as a tree; a tick changes the draft (as a box of the matrix does). */
function AllKeys({ client, read, draft, setDraft, idx }: {
  client: IdentityClient; read: AccessRead; draft: Draft; setDraft: (d: Draft) => void; idx: Map<string, KeyInfo>
}) {
  const tree = useLookup(['identity', 'permission-tree'], client.permissionTree)
  const saved = (k: string) => idx.get(k)?.cell.given ?? false
  return (
    <QueryState q={tree}>
      {(groups) => {
        const keys = new Set<string>()
        const walk = (ns: (typeof groups)[number]['permissions']) => ns.forEach((n) => { if (isGiven(idx, draft, n.key)) keys.add(n.key); walk(n.children) })
        groups.forEach((g) => walk(g.permissions))
        return (
          <Stack gap={2}>
            <Text size="sm" tone="muted">Every permission as the modules define it. Ticks here wait in the unsaved changes below, as in the matrix.</Text>
            <PermissionEditor groups={groups} value={keys} bulk={false} removeNeedsHeld disabled={!!read.locks.keys || !read.owner_active}
              onChange={(next) => {
                const changed = { ...draft.keys }
                const all = new Set([...keys, ...next])
                for (const k of all) {
                  const on = next.has(k)
                  if (on === saved(k)) delete changed[k]
                  else changed[k] = on
                }
                setDraft({ ...draft, keys: changed })
              }} />
          </Stack>
        )
      }}
    </QueryState>
  )
}
