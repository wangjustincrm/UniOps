import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { ApiError } from '../resource/httpClient'
import { Cluster } from '../primitives/Layout'
import { Badge } from '../primitives/shell'
import { Text } from '../primitives/Text'
import type { IdentityClient, PersonSignInCode, UserRead } from './client'
import { ReasonDialog } from './UserSignInTab'

export const SIGN_IN_CODE_KEY = ['identity', 'sign-in-code'] as const
const OWN_OFF = 'You cannot stop being asked for a sign-in code yourself: another administrator has to.'
export const NO_ADDRESS = 'This person has no e-mail address: while they are asked for a code they cannot sign in. Add an address first.'

/** Why the flag does or does not count now, in words (the server, the company's mode). */
export function codeNote(c: Pick<PersonSignInCode, 'mode' | 'server_allows' | 'ask'>): string {
  if (!c.server_allows) return 'Has no effect: sign-in codes are off on this server.'
  if (c.mode === 'off') return 'Has no effect: the company setting is off (Sign-in provider page).'
  if (c.mode === 'everyone') return 'Everyone is asked anyway (the company setting, Sign-in provider page).'
  return c.ask ? 'Asked for a code by e-mail after the password.' : 'Not asked: only the people chosen are (the company setting).'
}

/** "Ask for a sign-in code" on a person (identity.users.manage, a reason; audited). ON for anyone, OFF never on your
 *  own record and, by the server, never on someone stronger. Saying ON without an address warns first; after ON the
 *  sessions already open go on without a code, so "Sign out everywhere" is offered (identity.users.sessions). */
export function SignInCodeSection({ client, user, own, sessions }: {
  client: IdentityClient; user: Pick<UserRead, 'id' | 'display_name'>; own: boolean; sessions: boolean
}) {
  const q = useLookup([...SIGN_IN_CODE_KEY, user.id], () => client.personSignInCode(user.id))
  const [asking, setAsking] = useState<boolean | null>(null)  // the value being set
  const [turnedOn, setTurnedOn] = useState(false)
  const [signOut, setSignOut] = useState(false)
  if (q.error instanceof ApiError && q.error.status === 404) return null  // the sign-in provider is not hosted here
  return (
    <QueryState q={q}>
      {(c) => (
        <Section title="Sign-in code">
          <Cluster gap={2}>
            {c.ask ? <Badge variant="success">Ask for a sign-in code: on</Badge> : <Badge variant="neutral">Ask for a sign-in code: off</Badge>}
            {c.ask
              ? <ActionButton size="sm" variant="secondary" permission="identity.users.manage" disabled={own} disabledReason={OWN_OFF}
                  onAction={() => setAsking(false)}>Stop asking</ActionButton>
              : <ActionButton size="sm" permission="identity.users.manage" onAction={() => setAsking(true)}>Ask for a sign-in code</ActionButton>}
          </Cluster>
          <Text size="sm" tone="muted">{codeNote(c)}</Text>
          {c.ask && !c.has_email && c.server_allows && c.mode !== 'off' && <Text size="sm" tone="danger" role="alert">{NO_ADDRESS}</Text>}
          {turnedOn && (
            <Cluster gap={2}>
              <Text size="sm" role="status">Sessions already open go on without a code until they end.</Text>
              {sessions && (
                <ActionButton size="sm" variant="secondary" permission="identity.users.sessions"
                  onAction={() => setSignOut(true)}>Sign out everywhere</ActionButton>
              )}
            </Cluster>
          )}
          {asking !== null && (
            <ReasonDialog permission="identity.users.manage"
              title={asking ? `Ask ${user.display_name} for a sign-in code` : `Stop asking ${user.display_name} for a sign-in code`}
              action={asking ? 'Ask for a code' : 'Stop asking'}
              description={asking
                ? `${c.has_email ? 'After the password, a code goes to their e-mail address.' : NO_ADDRESS} ${codeNote({ ...c, ask: true })}`
                : 'They sign in with the password alone again, unless the company setting asks everyone.'}
              done={asking ? `${user.display_name} is asked for a sign-in code.` : `${user.display_name} is no longer asked for a sign-in code.`}
              onDone={async (reason) => {
                const out = await client.setPersonSignInCode(user.id, asking, reason)
                await q.refetch()
                setTurnedOn(asking)
                return out
              }}
              onClose={() => setAsking(null)} />
          )}
          {signOut && (
            <ReasonDialog title={`Sign ${user.display_name} out everywhere`} permission="identity.users.sessions" action="Sign out everywhere"
              description="Every live session of this person ends now. Their next sign-in asks for the code."
              onDone={(r) => client.signOutEverywhere(user.id, r)} onClose={() => { setSignOut(false); setTurnedOn(false) }} />
          )}
        </Section>
      )}
    </QueryState>
  )
}
