import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { FormDialog } from '../patterns/FormDialog'
import { Textarea } from '../primitives/FieldInputs'
import { Cluster, Stack } from '../primitives/Layout'
import { IDENTITY_ERRORS, type IdentityClient, type ImpersonationStarted, type UserRead } from './client'

/** Login-as's one question: why (required, kept with the session). The server checks the rest (R11): the key, not
 *  yourself, and a person holding no permission you lack — its refusal is said in the dialog. */
export function LoginAsDialog({ client, user, onOpenChange, onStarted }: {
  client: IdentityClient
  user: Pick<UserRead, 'id' | 'display_name'>
  onOpenChange: (open: boolean) => void
  onStarted: (session: ImpersonationStarted) => void
}) {
  const [reason, setReason] = useState('')
  return (
    <FormDialog open onOpenChange={onOpenChange} title={`Log in as ${user.display_name}`}
      description="You act as this person for 30 minutes (never extended), and everything you do is recorded with both names. Users, roles and units cannot be changed meanwhile.">
      <Stack gap={3}>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium text-neutral-700">Reason (required)</span>
          <Textarea rows={3} value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
        </label>
        <Cluster gap={2} className="justify-end">
          <ActionButton variant="secondary" onAction={() => onOpenChange(false)}>Cancel</ActionButton>
          <ActionButton permission="identity.users.impersonate" errorMessages={IDENTITY_ERRORS}
            disabled={!reason.trim()} disabledReason="Say why first."
            onAction={async () => onStarted(await client.impersonate(user.id, reason.trim()))}>Log in as {user.display_name}</ActionButton>
        </Cluster>
      </Stack>
    </FormDialog>
  )
}
