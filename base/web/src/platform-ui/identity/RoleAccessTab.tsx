import { useState } from 'react'
import { Cluster, Stack } from '../primitives/Layout'
import { Button } from '../primitives/shell'
import { AccessScreen } from './AccessScreen'
import type { IdentityClient } from './client'
import { RolePermissionsTab } from './RolePermissionsTab'

/** A role's Access tab: the matrix (AccessScreen). "Advanced: all keys" keeps the permission tree (every key, as the
 *  modules define them, with its own Save), behind a link. */
export function RoleAccessTab({ client, roleId }: { client: IdentityClient; roleId: number }) {
  const [advanced, setAdvanced] = useState(false)
  const link = (
    <Button type="button" variant="ghost" size="sm" onClick={() => setAdvanced((a) => !a)}>
      {advanced ? 'Back to the matrix' : 'Advanced: all keys'}
    </Button>
  )
  if (advanced) {
    return (
      <Stack gap={3}>
        <Cluster gap={2} justify="end">{link}</Cluster>
        <RolePermissionsTab client={client} roleId={roleId} />
      </Stack>
    )
  }
  return <AccessScreen client={client} owner="role" ownerId={roleId} slots={{ toolbar: () => link }} />
}
