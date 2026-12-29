import type { ReactNode } from 'react'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { useLookup } from '../patterns/useRecord'
import { businessErrorOf } from '../resource/businessError'
import type { HttpClient } from '../resource/ResourceClient'
import { Callout } from '../primitives/Callout'
import { Collapsible } from '../primitives/Collapsible'
import { CopyButton } from '../primitives/Copy'
import { Cluster, Stack } from '../primitives/Layout'
import { PageHeader } from '../primitives/PageHeader'
import { Badge } from '../primitives/shell'
import { StatCard } from '../primitives/StatCard'
import { Tabs } from '../primitives/Tabs'
import { Text } from '../primitives/Text'

// The dry run of moving people and a module's grants from identity-api into the base (docs/design/identity-migration-plan.md).
// READ ONLY: the screen shows what `--apply` would do and the command; it never writes and never runs the command,
// which stays a CLI step run with the user present.

export type MovePart = 'people' | 'grants'

/** One person or grant the run would touch. People carry the person fields; grants a role and a key. The e-mail is
 *  masked by the server (a…@x). */
export interface MoveRow {
  user_id?: string | null
  name?: string | null
  email?: string | null
  login?: string | null
  role?: string | null
  key?: string | null
  /** field → [from, to] */
  changes?: Record<string, [unknown, unknown]>
}
export interface MoveSkip extends MoveRow { reason: string; holds_moved_role?: boolean }
/** A conflict (that one person or grant is left as it is) or a refusal (the whole apply stops). */
export interface MoveIssue extends MoveRow { code: string; message: string; keys?: string[] | null }
export interface MoveKept extends MoveRow { reason: string }
export interface MoveSettings {
  issuer: string
  email_code: { server: boolean; mailer: boolean; company_today: boolean | null; mode_now: string; mode_after: string }
  password_expiry_days: { server: number; company_today: number | null }
}
export interface MovePlan {
  command: string
  applied: false
  settings: MoveSettings
  create: MoveRow[]
  update: MoveRow[]
  skip: MoveSkip[]
  kept: MoveKept[]
  conflicts: MoveIssue[]
  refusals: MoveIssue[]
  notices: string[]
  unchanged: number
  counts: Record<string, number>
}

export interface IdentityMoveClient { plan: (part: MovePart) => Promise<MovePlan> }

export function createIdentityMoveClient(http: HttpClient, basePath = '/identity/move-from-uniops'): IdentityMoveClient {
  return { plan: (part) => http.get<MovePlan>(`${basePath}/${part}/plan`) }
}

export const MOVE_KEYS = ['identity.users.manage', 'identity.roles.manage'] as const

/** What a refusal or a conflict is, in words; the server's own message says which person and why. An unknown code
 *  still shows, by its message. */
export const ISSUE_TITLE: Record<string, string> = {
  shared_email: 'Two people share this e-mail address',
  email_is_login: "This address is another person's login",
  login_taken: 'The login is already taken',
  link_other_person: 'A sign-in link here names another person',
  retired_primary_role: 'A retired main role holds moved keys (the person would lose them)',
  undeclared_key: 'A key no module declares',
  no_manager: 'Nobody would be left to manage people and roles',
  starting_set_mismatch: "The Administrator's keys differ from its starting set",
  deactivated_here: 'Deactivated here after the move: not turned back on',
  retired_here: 'The role is retired here: it is not given back',
  no_admin_role: 'There is no Administrator role here',
}
const titleOf = (code: string) => ISSUE_TITLE[code] ?? code.replace(/[_.]/g, ' ').replace(/^./, (c) => c.toUpperCase())

const COUNT_LABEL: Record<string, string> = {
  create: 'To add', update: 'To change', unchanged: 'Unchanged', skip: 'Skipped', kept: 'Kept as they are',
  conflicts: 'Conflicts', refusals: 'Refusals',
}
const MODE: Record<string, string> = { off: 'Nobody', per_user: 'Only the people chosen', everyone: 'Everyone' }
const show = (v: unknown) => (v === null || v === undefined || v === '' ? '—' : typeof v === 'boolean' ? (v ? 'Yes' : 'No') : String(v))

/** Who or what a row names: a person, a role's key, or a role given to a person (a grant's holder row, key null).
 *  An issue may name nobody (no_manager): then nothing, and its own words say it. */
function who(r: MoveRow): string | null {
  const person = [r.name, r.email, r.login && r.login !== r.email ? `login ${r.login}` : null].filter(Boolean).join(' · ')
  if (r.role) return r.key ? `${r.role} → ${r.key}` : person ? `${r.role} → ${person}` : `Role ${r.role}`
  if (person) return person
  if (r.key) return r.key
  return r.user_id ?? null
}

/** A list of blocks, not a table: each row reads whole at 390 px. */
function Rows<T extends MoveRow>({ label, rows, extra }: { label: string; rows: T[]; extra?: (r: T) => ReactNode }) {
  if (rows.length === 0) return <Text size="sm" tone="muted">None.</Text>
  return (
    <ul aria-label={label} className="flex flex-col gap-2">
      {rows.map((r, i) => (
        <li key={`${r.user_id ?? r.role ?? ''}:${r.key ?? ''}:${i}`} className="min-w-0 rounded-md border border-neutral-200 bg-white px-3 py-2">
          {who(r) !== null && <Text size="sm" className="break-words font-medium">{who(r)}</Text>}
          {extra?.(r)}
          {r.changes && Object.keys(r.changes).length > 0 && (
            <ul className="mt-1 flex flex-col gap-0.5">
              {Object.entries(r.changes).map(([field, [from, to]]) => (
                <li key={field}><Text size="sm" tone="muted" className="break-words">{field}: {show(from)} → {show(to)}</Text></li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  )
}

const issueText = (r: MoveIssue) => (
  <>
    <Text size="sm" className="break-words">{titleOf(r.code)}: {r.message}</Text>
    {r.keys && r.keys.length > 0 && <Text size="sm" tone="muted" className="break-words">Keys: {r.keys.join(', ')}</Text>}
  </>
)

/** Today's settings (identity-api) beside what the base would do: a weaker one is said in words. */
function SettingsSection({ s }: { s: MoveSettings }) {
  const code = s.email_code, expiry = s.password_expiry_days
  const codeHere = !code.server ? 'Off on this server' : !code.mailer ? 'On, but no mailer is set' : MODE[code.mode_after] ?? code.mode_after
  const codeToday = code.company_today === null ? 'Everyone (no company setting)' : code.company_today ? 'Everyone' : 'Only the people chosen'
  const codeWeaker = (code.company_today !== false || code.mode_now !== 'off') && (!code.server || !code.mailer || code.mode_after === 'off')
  const expiryWeaker = (expiry.company_today ?? 0) > 0 && expiry.server === 0
  const days = (n: number | null) => (!n ? 'Never' : `${n} day${n === 1 ? '' : 's'}`)
  const rows: [string, string, string][] = [
    ['Who is asked for a sign-in code', codeToday, codeHere],
    ['Passwords expire after', days(expiry.company_today), days(expiry.server)],
  ]
  return (
    <Section title="Settings: today and here">
      <Text size="sm" tone="muted" className="break-words">Signs in at {s.issuer}</Text>
      <dl className="flex flex-col gap-2">
        {rows.map(([name, today, here]) => (
          <div key={name} className="flex flex-col gap-0.5 rounded-md border border-neutral-200 bg-white px-3 py-2 sm:flex-row sm:gap-4">
            <dt className="text-sm font-medium sm:w-64">{name}</dt>
            <dd className="text-sm">Today: {today}</dd>
            <dd className="text-sm">Here: {here}</dd>
          </div>
        ))}
      </dl>
      {codeWeaker && (
        <Callout tone="danger" title="Weaker than today: nobody would be asked for a sign-in code">
          Turn the sign-in code on for this server and set its mailer before the move.
        </Callout>
      )}
      {expiryWeaker && (
        <Callout tone="warning" title="Weaker than today: passwords would never expire">
          Set the password expiry on this server to today's {days(expiry.company_today)}.
        </Callout>
      )}
    </Section>
  )
}

function PlanView({ plan, part }: { plan: MovePlan; part: MovePart }) {
  const counts: [string, number][] = [
    ['create', plan.create.length], ['update', plan.update.length], ['unchanged', plan.unchanged],
    ['skip', plan.skip.length], ['kept', plan.kept.length], ['conflicts', plan.conflicts.length],
    ['refusals', plan.refusals.length],
  ]
  const extra = Object.entries(plan.counts).filter(([k]) => !(k in COUNT_LABEL))
  // a grant's skipped row is a holder of a moved role by what it is
  const holds = (s: MoveSkip) => !!s.holds_moved_role || (part === 'grants' && !!s.role)
  const held = plan.skip.filter(holds)
  const others = plan.skip.filter((s) => !holds(s))
  // grants: a key given to a role, or a role given to a person (key null)
  const keys = plan.create.filter((r) => part === 'grants' && r.key)
  const added = part === 'grants' ? plan.create.filter((r) => !r.key) : plan.create
  return (
    <Stack gap={6}>
      {plan.refusals.length > 0 ? (
        <Callout tone="danger" label="This would stop the move"
          title={`This would stop the move: ${plan.refusals.length} ${plan.refusals.length === 1 ? 'problem' : 'problems'} to fix first`}>
          <Text size="sm">Nothing is applied while any of these is left. Fix each one where the person or role is kept today, then run the dry run again.</Text>
          <Rows label="Refusals" rows={plan.refusals} extra={issueText} />
        </Callout>
      ) : (
        <Callout tone="info" title="Nothing would stop the move">
          <Text size="sm">This is a dry run: nothing has been written.</Text>
        </Callout>
      )}
      {plan.notices.length > 0 && (
        <Callout tone="neutral" title="Notes">
          <ul className="flex flex-col gap-1">{plan.notices.map((n, i) => <li key={i}><Text size="sm" className="break-words">{n}</Text></li>)}</ul>
        </Callout>
      )}
      <section aria-label="Counts" className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
        {counts.map(([k, n]) => (
          <StatCard key={k} compact label={COUNT_LABEL[k]} count={n}
            tone={k === 'refusals' && n > 0 ? 'danger' : k === 'conflicts' && n > 0 ? 'warning' : 'neutral'} />
        ))}
        {extra.map(([k, n]) => <StatCard key={k} compact label={k.replace(/_/g, ' ')} count={n} />)}
      </section>
      <SettingsSection s={plan.settings} />
      <Section title={`Conflicts (${plan.conflicts.length})`}>
        <Text size="sm" tone="muted">Each one is left as it is here; the rest of the move goes on.</Text>
        <Rows label="Conflicts" rows={plan.conflicts} extra={issueText} />
      </Section>
      <Section title={`Skipped (${plan.skip.length})`}>
        {held.length > 0 && (
          <Callout tone="warning" title={`${held.length} skipped ${held.length === 1 ? 'person holds' : 'people hold'} a moved role`}>
            <Text size="sm">They hold it today, but not here until the reason is fixed.</Text>
            <Rows label="Skipped who hold a moved role" rows={held} extra={(r) => <Text size="sm" tone="muted">{r.reason}</Text>} />
          </Callout>
        )}
        {others.length > 0 ? (
          <Collapsible title={`${others.length} other skipped`}>
            <Rows label="Other skipped" rows={others} extra={(r) => <Text size="sm" tone="muted">{r.reason}</Text>} />
          </Collapsible>
        ) : held.length === 0 && <Text size="sm" tone="muted">None.</Text>}
      </Section>
      {part === 'grants' && (
        <Section title={`Keys to give roles (${keys.length})`}>
          <Collapsible title="Show which" defaultOpen={keys.length <= 10}><Rows label="Keys to give roles" rows={keys} /></Collapsible>
        </Section>
      )}
      <Section title={part === 'grants' ? `Roles to give people (${added.length})` : `To add (${added.length})`}>
        <Collapsible title="Show who" defaultOpen={added.length <= 10}>
          <Rows label={part === 'grants' ? 'Roles to give people' : 'To add'} rows={added} />
        </Collapsible>
      </Section>
      {(part === 'people' || plan.update.length > 0) && (
        <Section title={`To change (${plan.update.length})`}>
          <Collapsible title="Show what" defaultOpen={plan.update.length <= 10}><Rows label="To change" rows={plan.update} /></Collapsible>
        </Section>
      )}
      {plan.kept.length > 0 && (
        <Section title={`Kept as they are (${plan.kept.length})`}>
          <Rows label="Kept as they are" rows={plan.kept} extra={(r) => <Text size="sm" tone="muted">{r.reason}</Text>} />
        </Section>
      )}
      <Section title="To apply">
        <Text size="sm">This screen never applies. Someone at the server runs the command below, with the user present, after a backup:</Text>
        <Cluster gap={2} className="min-w-0">
          <code className="min-w-0 break-all rounded bg-neutral-100 px-2 py-1 text-sm">{plan.command}</code>
          <CopyButton text={plan.command} label="Copy the command" />
        </Cluster>
      </Section>
    </Stack>
  )
}

function PartView({ client, part }: { client: IdentityMoveClient; part: MovePart }) {
  const q = useLookup(['identity', 'move-from-uniops', part], () => client.plan(part))
  // No source is a state of this server, not a failure: said calmly, no Retry (it would answer the same)
  if (q.isError && businessErrorOf(q.error)?.code === 'move.no_source') {
    return (
      <Callout tone="neutral" title="No source is configured" label="No source">
        <Text size="sm">This server has nothing to move from, so there is no dry run to show. The report appears here once the
          app names a source.</Text>
      </Callout>
    )
  }
  return (
    <QueryState q={q}>
      {(plan) => <PlanView plan={plan} part={part} />}
    </QueryState>
  )
}

/** "Identity import: dry run": what moving people (and, at the cut-over, a module's grants) from identity-api would do.
 *  Needs identity.users.manage and identity.roles.manage, as its read does. Read only. */
export function IdentityMovePage({ client }: { client: IdentityMoveClient }) {
  const users = useCan(MOVE_KEYS[0]), roles = useCan(MOVE_KEYS[1])
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <PageHeader title="Identity import: dry run" />
      <Cluster gap={2}><Badge variant="info">Read only</Badge><Text size="sm" tone="muted">Nothing here writes.</Text></Cluster>
      {!(users && roles) ? (
        <Callout tone="neutral" title="You cannot see this report">
          It needs both "Manage people" and "Manage roles" (identity.users.manage and identity.roles.manage).
        </Callout>
      ) : (
        <Tabs ariaLabel="What the run moves" defaultValue="people" items={[
          { value: 'people', label: 'People', content: <PartView client={client} part="people" /> },
          { value: 'grants', label: 'Grants', content: <PartView client={client} part="grants" /> },
        ]} />
      )}
    </div>
  )
}
