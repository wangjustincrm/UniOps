import { useState, type ReactNode } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { FormDialog } from '../patterns/FormDialog'
import { useLookup } from '../patterns/useRecord'
import { Cluster, Stack } from '../primitives/Layout'
import { Text } from '../primitives/Text'
import { IDENTITY_ERRORS, type IdentityClient } from './client'
import { SIGN_IN_CODE_KEY } from './SignInCodeSection'

/** The person menu's "Ask me for a sign-in code" (your own, no key): offered only while the company asks the people
 *  chosen, the server allows codes, you have an e-mail address and are not asked yet. ON only: only an administrator
 *  turns it off. Not during a Login-as (`enabled` false; the server refuses it then too). The app puts `action` in the
 *  person menu and renders `dialog`. */
export function useAskMeForCode(client: IdentityClient, enabled: boolean): {
  action: { label: string; onSelect: () => void } | null; dialog: ReactNode
} {
  // rarely changes (an administrator, or you here): read once per page load, not on every focus
  const q = useLookup(enabled ? [...SIGN_IN_CODE_KEY, 'me'] : null, client.mySignInCode, { staleTime: Infinity })
  const [open, setOpen] = useState(false)
  const c = q.data
  const offered = enabled && !!c && c.mode === 'per_user' && c.server_allows && c.has_email && !c.ask
  const dialog = open ? (
    <FormDialog open onOpenChange={setOpen} title="Ask me for a sign-in code"
      description="After your password, a code goes to your e-mail address, at every sign-in. Only an administrator can turn this off again.">
      <Stack gap={3}>
        <Text size="sm" tone="muted">Sessions already open stay signed in.</Text>
        <Cluster gap={2} className="justify-end">
          <ActionButton variant="secondary" onAction={() => setOpen(false)}>Cancel</ActionButton>
          <ActionButton errorMessages={IDENTITY_ERRORS} done="From your next sign-in you are asked for a code."
            onAction={async () => { const out = await client.askMeForSignInCode(); await q.refetch(); setOpen(false); return out }}>
            Ask me for a code
          </ActionButton>
        </Cluster>
      </Stack>
    </FormDialog>
  ) : null
  return { action: offered ? { label: 'Ask me for a sign-in code', onSelect: () => setOpen(true) } : null, dialog }
}
