import { useState } from 'react'
import type { ReactNode } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { FormDialog } from '../patterns/FormDialog'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import type { ColumnDef } from '../primitives/DataTable'
import { Checkbox } from '../primitives/Checkbox'
import { Textarea } from '../primitives/FieldInputs'
import { formatDateTime } from '../primitives/format'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { Badge, Input } from '../primitives/shell'
import { Text } from '../primitives/Text'
import { SignInCodeSection } from './SignInCodeSection'
import { IDENTITY_ERRORS, type IdentityClient, type LiveSignInSession, type PasswordLinkSent, type SignInAccount, type SignInLock, type SignInSessions, type UserRead } from './client'

const OWN = 'You cannot change your own sign-in; another administrator has to.'

/** A reason, then the action: the dialog every change on this tab goes through (the server refuses an empty one). */
export function ReasonDialog({ title, description, action, permission, onDone, onClose, done = 'Done', children }: {
  title: string; description: string; action: string; permission: string
  onDone: (reason: string) => Promise<unknown>; onClose: () => void
  /** The success toast's words, from the action's answer (where the eye is: the section may be below the fold). */
  done?: string | ((result: unknown) => string)
  /** More choices under the reason (Unlink's "Also sign out everywhere"). */
  children?: ReactNode
}) {
  const [reason, setReason] = useState('')
  return (
    <FormDialog open onOpenChange={(o) => { if (!o) onClose() }} title={title} description={description}>
      <Stack gap={3}>
        <label className="flex flex-col gap-1 text-sm">
          <span className="font-medium text-neutral-700">Reason (required)</span>
          <Textarea rows={3} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
        </label>
        {children}
        <Cluster gap={2} className="justify-end">
          <ActionButton variant="secondary" onAction={onClose}>Cancel</ActionButton>
          <ActionButton permission={permission} errorMessages={IDENTITY_ERRORS} done={done}
            disabled={!reason.trim()} disabledReason="Say why first."
            onAction={async () => { const result = await onDone(reason.trim()); onClose(); return result }}>{action}</ActionButton>
        </Cluster>
      </Stack>
    </FormDialog>
  )
}

function Accounts({ client, user, own }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'display_name'>; own: boolean }) {
  const q = useLookup(['identity', 'sign-in-accounts', user.id], () => client.signInAccounts(user.id))
  const [issuer, setIssuer] = useState('')
  const [subject, setSubject] = useState('')
  const [reason, setReason] = useState('')
  const [unlink, setUnlink] = useState<SignInAccount | null>(null)
  // a session does not record which account opened it: unlinking a stolen account signs out too, unless unticked
  const canSignOut = useCan('identity.users.sessions')
  const [signOut, setSignOut] = useState(true)
  const live: ColumnDef<SignInAccount, unknown>[] = [
    { id: 'issuer', header: 'Provider', cell: ({ row }) => row.original.issuer },
    { id: 'subject', header: 'Account', cell: ({ row }) => <code className="break-all">{row.original.subject}</code> },
    { id: 'linked', header: 'Linked', cell: ({ row }) => `${formatDateTime(row.original.granted_at)} · ${row.original.granted_by_name}` },
    { id: 'reason', header: 'Reason', cell: ({ row }) => row.original.reason ?? '—' },
    { id: 'unlink', header: '', meta: { card: 'badge' }, cell: ({ row }) => (
      <ActionButton size="sm" variant="secondary" permission="identity.users.sign_in" disabled={own} disabledReason={OWN}
        onAction={() => setUnlink(row.original)}>Unlink</ActionButton>
    ) },
  ]
  const history: ColumnDef<SignInAccount, unknown>[] = [
    { id: 'account', header: 'Account', cell: ({ row }) => `${row.original.issuer} · ${row.original.subject}` },
    { id: 'linked', header: 'Linked', cell: ({ row }) => `${formatDateTime(row.original.granted_at)} · ${row.original.granted_by_name}${row.original.reason ? ` — ${row.original.reason}` : ''}` },
    { id: 'status', header: 'Status', cell: ({ row }) => row.original.revoked_at
      ? `Unlinked ${formatDateTime(row.original.revoked_at)} · ${row.original.revoked_by_name ?? ''}${row.original.revoke_reason ? ` — ${row.original.revoke_reason}` : ''}`
      : <Badge variant="success">Active</Badge> },
  ]
  return (
    <QueryState q={q}>
      {(data) => {
        const defaultIssuer = data.history[0]?.issuer ?? ''
        const iss = issuer || defaultIssuer
        const missing = !iss.trim() || !subject.trim() ? 'Enter the provider and the account first.' : !reason.trim() ? 'Say why first.' : null
        return (
          <Stack gap={4}>
            <Section title="Sign-in accounts">
              <Text size="sm" tone="muted">The accounts at the sign-in provider that sign {user.display_name} in. Nobody is ever matched by e-mail.</Text>
              <LocalTable<SignInAccount> ariaLabel="Sign-in accounts" columns={live} rows={data.live} rowKey={(r) => r.id}
                emptyTitle="No account: this person cannot sign in" />
              <Stack gap={2}>
                <Cluster gap={2}>
                  <Input aria-label="Provider" placeholder="Provider (issuer URL)" value={iss} disabled={own} className="w-72"
                    onChange={(e) => setIssuer(e.target.value)} />
                  <Input aria-label="Account" placeholder="Account (subject)" value={subject} disabled={own} className="w-64"
                    onChange={(e) => setSubject(e.target.value)} />
                  <Input aria-label="Reason for linking" placeholder="Reason (required)" value={reason} disabled={own} className="w-64"
                    maxLength={500} onChange={(e) => setReason(e.target.value)} />
                  <ActionButton size="sm" permission="identity.users.sign_in" errorMessages={IDENTITY_ERRORS} done="Linked"
                    disabled={own || missing !== null} disabledReason={own ? OWN : missing ?? undefined}
                    onAction={async () => {
                      await client.linkAccount(user.id, iss.trim(), subject.trim(), reason.trim())
                      setSubject(''); setReason('')
                    }}>Link account</ActionButton>
                </Cluster>
                <Text size="sm" tone="muted">
                  {own ? OWN : 'A linked account signs in as this person from then on.'}
                </Text>
              </Stack>
            </Section>
            <Section title="Account history">
              <LocalTable<SignInAccount> ariaLabel="Account history" columns={history} rows={data.history} rowKey={(r) => r.id} emptyTitle="No history yet" />
            </Section>
            {unlink && (
              <ReasonDialog title={`Unlink ${unlink.subject}`} permission="identity.users.sign_in" action="Unlink"
                description="This account will no longer sign this person in. The row stays in the history."
                onDone={(r) => client.unlinkAccount(user.id, unlink.id, r, canSignOut && signOut)}
                onClose={() => { setUnlink(null); setSignOut(true) }}>
                {canSignOut
                  ? <Checkbox checked={signOut} onCheckedChange={setSignOut} label="Also sign out everywhere (sessions already open end now, with the same reason)" />
                  : <Text size="sm" tone="muted">Sessions already open stay until they end: signing out everywhere needs another permission.</Text>}
              </ReasonDialog>
            )}
          </Stack>
        )
      }}
    </QueryState>
  )
}

function Sessions({ client, user, own }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'display_name'>; own: boolean }) {
  const q = useLookup(['identity', 'sign-in-sessions', user.id], () => client.signInSessions(user.id))
  const [asking, setAsking] = useState(false)
  const live: ColumnDef<LiveSignInSession, unknown>[] = [
    { id: 'started', header: 'Signed in', cell: ({ row }) => formatDateTime(row.original.started_at) },
    { id: 'seen', header: 'Last active', cell: ({ row }) => formatDateTime(row.original.last_seen_at) },
    { id: 'ends', header: 'Ends', cell: ({ row }) => formatDateTime(row.original.ends_at) },
    { id: 'ip', header: 'Address', cell: ({ row }) => row.original.ip ?? '—' },
    { id: 'browser', header: 'Browser', cell: ({ row }) => <span className="break-all">{row.original.browser ?? '—'}</span> },
    { id: 'login_as', header: 'Login-as', cell: ({ row }) => row.original.login_as ? <Badge variant="warning">Acting as someone</Badge> : '—' },
  ]
  type Done = SignInSessions['signed_out'][number]
  const done: ColumnDef<Done, unknown>[] = [
    { id: 'at', header: 'When', cell: ({ row }) => `${formatDateTime(row.original.at)} · ${row.original.by_name}` },
    { id: 'reason', header: 'Reason', cell: ({ row }) => row.original.reason },
    { id: 'sessions', header: 'Sessions ended', cell: ({ row }) => String(row.original.sessions) },
  ]
  return (
    <QueryState q={q}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Sessions">
            <LocalTable<LiveSignInSession> ariaLabel="Live sessions" columns={live} rows={data.live} rowKey={(r) => r.started_at + (r.ip ?? '')}
              emptyTitle="Not signed in anywhere" />
            <Cluster gap={2}>
              <ActionButton size="sm" permission="identity.users.sessions" disabled={own || data.live.length === 0}
                disabledReason={own ? OWN : 'Not signed in anywhere: there is nothing to end.'}
                onAction={() => setAsking(true)}>Sign out everywhere</ActionButton>
            </Cluster>
            <Text size="sm" tone="muted">
              {own ? OWN : 'For a lost laptop or a suspected stolen session: every live session ends at once, and so does any Login-as by or of this person.'}
            </Text>
          </Section>
          <Section title="Signed out by an administrator">
            <LocalTable<Done> ariaLabel="Signed out by an administrator" columns={done} rows={data.signed_out} rowKey={(r) => r.at} emptyTitle="Never" />
          </Section>
          {asking && (
            <ReasonDialog title={`Sign ${user.display_name} out everywhere`} permission="identity.users.sessions" action="Sign out everywhere"
              description="Every live session of this person ends now. They can sign in again unless their account is unlinked or deactivated."
              onDone={(r) => client.signOutEverywhere(user.id, r)} onClose={() => setAsking(false)} />
          )}
        </Stack>
      )}
    </QueryState>
  )
}

const OWN_LOCK = 'You cannot unlock yourself; another administrator has to.'

/** The lockout (provider slice 2): too many failed sign-ins lock a person for a while; an administrator with
 *  identity.users.unlock can end it now, with a reason. */
function Lock({ client, user, own }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'display_name'>; own: boolean }) {
  const q = useLookup(['identity', 'sign-in-lock', user.id], () => client.signInLock(user.id))
  const [asking, setAsking] = useState(false)
  type LockRow = SignInLock['locks'][number]
  type UnlockRow = SignInLock['unlocks'][number]
  const locks: ColumnDef<LockRow, unknown>[] = [
    { id: 'locked', header: 'Locked', cell: ({ row }) => formatDateTime(row.original.locked_at) },
    { id: 'until', header: 'Until', cell: ({ row }) => formatDateTime(row.original.until) },
    { id: 'unlocked', header: 'Unlocked early', cell: ({ row }) => row.original.unlocked_at ? formatDateTime(row.original.unlocked_at) : '—' },
  ]
  const unlocks: ColumnDef<UnlockRow, unknown>[] = [
    { id: 'at', header: 'When', cell: ({ row }) => `${formatDateTime(row.original.at)} · ${row.original.by_name}` },
    { id: 'reason', header: 'Reason', cell: ({ row }) => row.original.reason },
  ]
  return (
    <QueryState q={q}>
      {(data) => (
        <Stack gap={4}>
          <Section title="Lockout">
            <Cluster gap={2}>
              {data.locked_until
                ? <Badge variant="warning">Locked until {formatDateTime(data.locked_until)}</Badge>
                : <Badge variant="success">Not locked</Badge>}
              <ActionButton size="sm" permission="identity.users.unlock" disabled={own || !data.locked_until}
                disabledReason={own ? OWN_LOCK : 'Not locked: there is nothing to unlock.'}
                onAction={() => setAsking(true)}>Unlock</ActionButton>
            </Cluster>
            <Text size="sm" tone="muted">
              {own ? OWN_LOCK : 'Too many failed sign-ins lock a person for a while; it then ends by itself. Unlock ends it now.'}
            </Text>
            <LocalTable<LockRow> ariaLabel="Locks" columns={locks} rows={data.locks} rowKey={(r) => r.locked_at} emptyTitle="Never locked" />
          </Section>
          <Section title="Unlocked by an administrator">
            <LocalTable<UnlockRow> ariaLabel="Unlocked by an administrator" columns={unlocks} rows={data.unlocks} rowKey={(r) => r.at} emptyTitle="Never" />
          </Section>
          {asking && (
            <ReasonDialog title={`Unlock ${user.display_name}`} permission="identity.users.unlock" action="Unlock"
              description="The lock ends now and the failed tries are forgotten: this person can sign in again at once."
              done={`${user.display_name} is unlocked and can sign in again now.`}
              onDone={(r) => client.unlock(user.id, r)} onClose={() => setAsking(false)} />
          )}
        </Stack>
      )}
    </QueryState>
  )
}

const sentText = (s: PasswordLinkSent) =>
  `Sent to ${s.sent_to}. It works once, until ${formatDateTime(s.expires_at)}; a newer link replaces it.`
const OWN_LINK = 'You cannot send yourself a password link; another administrator has to.'

/** "Send a password link" (provider slice 4, identity.users.password_link): a one-time link by e-mail with which the
 *  person sets their password. With a reason; refused on your own record and, by the server, on a stronger person. */
function PasswordLink({ client, user, own }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'display_name'>; own: boolean }) {
  const [asking, setAsking] = useState(false)
  const [sent, setSent] = useState<PasswordLinkSent | null>(null)
  return (
    <Section title="Password">
      <Cluster gap={2}>
        <ActionButton size="sm" permission="identity.users.password_link" disabled={own} disabledReason={OWN_LINK}
          onAction={() => setAsking(true)}>Send a password link</ActionButton>
      </Cluster>
      <Text size="sm" tone="muted">
        {own ? OWN_LINK : 'A one-time link by e-mail lets this person set a new password: for a new person, or one who forgot theirs. Setting it signs them out everywhere.'}
      </Text>
      {sent && <Text size="sm" role="status">{sentText(sent)}</Text>}
      {asking && (
        <ReasonDialog title={`Send ${user.display_name} a password link`} permission="identity.users.password_link" action="Send link"
          description="A link goes to this person's e-mail address. It works once, for a short while, and any earlier link stops working."
          done={(r) => sentText(r as PasswordLinkSent)}
          onDone={async (r) => { const out = await client.sendPasswordLink(user.id, r); setSent(out); return out }}
          onClose={() => setAsking(false)} />
      )}
    </Section>
  )
}

/** A person's sign-in (P1.3 slice 4): their accounts at the provider (identity.users.sign_in) and their sessions
 *  (identity.users.sessions); each part only with its key. Every change takes a reason; on your own record they are
 *  shown disabled with why (the server refuses them anyway: sign_in.self), and a person holding a key you lack is
 *  refused by the server (sign_in.escalation), said in place. */
export function UserSignInTab({ client, user }: { client: IdentityClient; user: Pick<UserRead, 'id' | 'user_id' | 'display_name'> }) {
  const me = useLookup(['identity', 'me'], client.me)
  const own = me.data !== undefined && me.data.user_id === user.user_id
  const accounts = useCan('identity.users.sign_in')
  const sessions = useCan('identity.users.sessions')
  const unlock = useCan('identity.users.unlock')
  const passwordLink = useCan('identity.users.password_link')
  const code = useCan('identity.users.read')  // the section says nothing where the provider is not hosted
  // while the person is locked out the Lockout section comes first: the row's Unlock action opens this tab, and the
  // administrator sees what they came for without scrolling (the same query as the section's: read once)
  const lock = useLookup(unlock ? ['identity', 'sign-in-lock', user.id] : null, () => client.signInLock(user.id))
  const lockFirst = Boolean(lock.data?.locked_until)
  return (
    <Stack gap={6}>
      {unlock && lockFirst && <Lock client={client} user={user} own={own} />}
      {accounts && <Accounts client={client} user={user} own={own} />}
      {sessions && <Sessions client={client} user={user} own={own} />}
      {unlock && !lockFirst && <Lock client={client} user={user} own={own} />}
      {code && <SignInCodeSection client={client} user={user} own={own} sessions={sessions} />}
      {passwordLink && <PasswordLink client={client} user={user} own={own} />}
    </Stack>
  )
}
