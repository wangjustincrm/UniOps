// The gallery's sign-in accounts and sessions, beside identityMemory.ts (which owns the people and keys and passes them
// in), for the Sign-in tab (UserSignInTab). The identity service's rules: every change takes a reason, nobody changes
// their own sign-in (sign_in.self), and nobody changes the sign-in of a person who holds a key they lack
// (sign_in.escalation). Placeholders only: the provider and the accounts are made up.
import type { LiveSignInSession, SignInAccount, SignInAccounts, SignInSessions } from '@uniops/base-ui'

export interface SignInDeps {
  me: number
  myName: string
  /** The keys a person holds (every source), for the escalation rule. */
  keysOf: (userId: number) => string[]
  notHeld: (keys: string[]) => string[]
  refused: (code: string, message: string, details?: Record<string, unknown>) => Error
}

const ISSUER = 'https://sign-in.example.com'
const DAY = 86_400_000

export function signInMemory({ me, myName, keysOf, notHeld, refused }: SignInDeps) {
  const now = () => new Date().toISOString()
  const ago = (days: number) => new Date(Date.now() - days * DAY).toISOString()
  const soon = (hours: number) => new Date(Date.now() + hours * 3_600_000).toISOString()
  const account = (id: number, user: number, subject: string, days: number, reason: string, unlinked?: { days: number; reason: string }):
    SignInAccount & { user: number } => ({
    id, user, issuer: ISSUER, subject, reason, granted_at: ago(days), granted_by_name: 'Lee Martin',
    revoked_at: unlinked ? ago(unlinked.days) : null, revoked_by_name: unlinked ? 'Lee Martin' : null, revoke_reason: unlinked?.reason ?? null,
  })
  // Dana: one account now, an older one unlinked after a lost phone; two live sessions, one signed out last month.
  // Sam: one account; Sam holds books.close, which you do not, so every change to Sam's sign-in is refused.
  const accounts = [
    account(1, 2, 'dana.clarke-old', 120, 'New starter', { days: 40, reason: 'Phone lost; new account issued' }),
    account(2, 2, 'dana.clarke', 40, 'Replacement account after the lost phone'),
    account(3, 3, 'sam.patel', 90, 'New starter'),
  ]
  const sessions = new Map<number, LiveSignInSession[]>([
    [2, [
      { started_at: ago(0.1), last_seen_at: ago(0.01), ends_at: soon(7), ip: '10.10.1.5', browser: 'Chrome 131 on Windows', login_as: false },
      { started_at: ago(1), last_seen_at: ago(0.5), ends_at: soon(2), ip: '10.10.1.22', browser: 'Safari on iPhone', login_as: false },
    ]],
    [3, [{ started_at: ago(0.2), last_seen_at: ago(0.05), ends_at: soon(6), ip: '10.10.1.9', browser: 'Edge 131 on Windows', login_as: false }]],
  ])
  const signedOut = new Map<number, SignInSessions['signed_out']>([
    [2, [{ at: ago(40), by_name: 'Lee Martin', reason: 'Phone lost; ending every session', sessions: 3 }]],
  ])

  const accountsOf = (user: number): SignInAccounts => {
    const mine = accounts.filter((a) => a.user === user).toReversed()
    return { user_id: user, live: mine.filter((a) => !a.revoked_at), history: mine }
  }
  const sessionsOf = (user: number): SignInSessions => ({ user_id: user, live: sessions.get(user) ?? [], signed_out: signedOut.get(user) ?? [] })
  const mayChange = (user: number, reason: unknown) => {
    if (user === me) throw refused('sign_in.self', 'you cannot change your own sign-in')
    if (typeof reason !== 'string' || !reason.trim()) throw refused('sign_in.reason_required', 'a reason is required')
    const missing = notHeld(keysOf(user))
    if (missing.length) throw refused('sign_in.escalation', 'this person holds permissions you do not hold', { keys: missing })
  }
  const endAll = (user: number, reason: string) => {
    const n = (sessions.get(user) ?? []).length
    sessions.set(user, [])
    signedOut.set(user, [{ at: now(), by_name: myName, reason, sessions: n }, ...(signedOut.get(user) ?? [])])
  }

  /** GET: the person's accounts or sessions; undefined when the path is not one of these. */
  function get(path: string): unknown {
    const m = path.match(/^\/identity\/users\/(\d+)\/(sign-in-accounts|sessions)$/)
    if (!m) return undefined
    return m[2] === 'sessions' ? sessionsOf(Number(m[1])) : accountsOf(Number(m[1]))
  }

  /** POST: link, unlink (and maybe sign out everywhere), sign out everywhere; undefined when not one of these. */
  function post(path: string, body: unknown): unknown {
    const b = (body ?? {}) as { issuer?: string; subject?: string; reason?: string; sign_out?: boolean }
    const link = path.match(/^\/identity\/users\/(\d+)\/sign-in-accounts$/)
    if (link) {
      const user = Number(link[1])
      mayChange(user, b.reason)
      if (accounts.some((a) => !a.revoked_at && a.issuer === b.issuer && a.subject === b.subject)) throw refused('sign_in.account_taken', 'this account already signs someone in')
      accounts.push({ id: accounts.length + 1, user, issuer: b.issuer ?? '', subject: b.subject ?? '', reason: b.reason ?? null,
        granted_at: now(), granted_by_name: myName, revoked_at: null, revoked_by_name: null, revoke_reason: null })
      return accountsOf(user)
    }
    const unlink = path.match(/^\/identity\/users\/(\d+)\/sign-in-accounts\/(\d+)\/unlink$/)
    if (unlink) {
      const user = Number(unlink[1])
      mayChange(user, b.reason)
      const a = accounts.find((x) => x.id === Number(unlink[2]) && x.user === user)
      if (!a || a.revoked_at) throw refused('sign_in.account_unlinked', 'this account is already unlinked')
      Object.assign(a, { revoked_at: now(), revoked_by_name: myName, revoke_reason: b.reason })
      if (b.sign_out) endAll(user, b.reason!)
      return accountsOf(user)
    }
    const everywhere = path.match(/^\/identity\/users\/(\d+)\/sessions\/sign-out-everywhere$/)
    if (everywhere) {
      const user = Number(everywhere[1])
      mayChange(user, b.reason)
      endAll(user, b.reason!)
      return sessionsOf(user)
    }
    return undefined
  }

  return { get, post }
}
