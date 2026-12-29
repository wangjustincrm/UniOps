import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { Cluster } from '../primitives/Layout'
import { Select } from '../primitives/Select'
import { Badge } from '../primitives/shell'
import { Text } from '../primitives/Text'
import type { IdentityClient, SignInCodeModeName } from './client'
import { SIGN_IN_CODE_KEY } from './SignInCodeSection'
import { ReasonDialog } from './UserSignInTab'

export const MODE_LABEL: Record<SignInCodeModeName, string> = {
  off: 'Nobody', per_user: 'Only the people chosen', everyone: 'Everyone',
}
const MODE_HELP: Record<SignInCodeModeName, string> = {
  off: 'Nobody is asked for a code: the password alone signs in.',
  per_user: 'Only the people whose "Ask for a sign-in code" is on (each person\'s Sign-in tab) get a code by e-mail after the password.',
  everyone: 'Everyone gets a code by e-mail after the password. A person without an e-mail address cannot sign in.',
}
const OPTIONS = (Object.keys(MODE_LABEL) as SignInCodeModeName[]).map((m) => ({ value: m, label: MODE_LABEL[m] }))

/** Who is asked for the e-mailed sign-in code, for the whole company (identity.provider.read; changed with
 *  identity.provider.sign_in_code and a reason, audited). Under the server's own switch: off there, nobody is asked
 *  whatever is chosen here, and the page says so. */
export function SignInCodeModeSection({ client }: { client: IdentityClient }) {
  const q = useLookup([...SIGN_IN_CODE_KEY, 'mode'], client.signInCodeMode)
  const may = useCan('identity.provider.sign_in_code')
  const [pick, setPick] = useState<SignInCodeModeName | null>(null)
  const [asking, setAsking] = useState(false)
  return (
    <QueryState q={q}>
      {(m) => {
        const next = pick ?? m.mode
        return (
          <Section title="Sign-in code">
            <Cluster gap={2}>
              <Text size="sm">Who is asked for a code:</Text>
              <Badge variant={m.effective === 'off' ? 'neutral' : 'success'}>{MODE_LABEL[m.effective]}</Badge>
            </Cluster>
            {!m.server_allows && (
              <Text size="sm" tone="warning" role="status">
                Sign-in codes are off on this server: nobody is asked, whatever is chosen here.
              </Text>
            )}
            <Text size="sm" tone="muted">{MODE_HELP[m.mode]}</Text>
            {may && (
              <Cluster gap={2}>
                <Select aria-label="Who is asked for a sign-in code" value={next} className="w-64" options={OPTIONS}
                  onChange={(v) => setPick(v as SignInCodeModeName | null)} />
                <ActionButton size="sm" permission="identity.provider.sign_in_code" disabled={next === m.mode}
                  disabledReason="Choose another setting first." onAction={() => setAsking(true)}>Change</ActionButton>
              </Cluster>
            )}
            {asking && (
              <ReasonDialog permission="identity.provider.sign_in_code" action="Change"
                title={`Ask ${MODE_LABEL[next].toLowerCase()} for a sign-in code`}
                description={`${MODE_HELP[next]} It counts from the next sign-in: nobody is signed out.`}
                done={`From the next sign-in: ${MODE_LABEL[next].toLowerCase()} is asked for a code.`}
                onDone={async (reason) => { const out = await client.setSignInCodeMode(next, reason); await q.refetch(); setPick(null); return out }}
                onClose={() => setAsking(false)} />
            )}
          </Section>
        )
      }}
    </QueryState>
  )
}
