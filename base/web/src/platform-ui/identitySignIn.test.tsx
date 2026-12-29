import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, type IdentityClient, type SignInAccounts, type SignInLock, type SignInSessions } from './index'
import { UserSignInTab } from './identity/UserSignInTab'

// P1.3 slice 4 in the UI: a person's sign-in accounts and sessions. Every refusal has its admission beside it.

const ISSUER = 'https://idp.example/dex'
const REX = { id: 7, user_id: 'u-rex', display_name: 'Rex Reader' }
const ACCOUNT = { id: 1, issuer: ISSUER, subject: 'rex-1', reason: null, revoke_reason: null, granted_at: '2026-12-16T09:00:00Z',
  granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null }
const SESSION = { started_at: '2026-12-16T09:00:00Z', last_seen_at: '2026-12-16T09:10:00Z', ends_at: '2026-12-16T09:40:00Z',
  ip: '10.10.1.9', browser: 'Firefox', login_as: false }

const LOCK = { locked_at: '2026-12-16T09:00:00Z', until: '2026-12-16T09:15:00Z', unlocked_at: null }

function setup(opts: { me?: string; can?: (k: string) => boolean; sessions?: typeof SESSION[]; locked?: boolean } = {}) {
  let lock: SignInLock = opts.locked
    ? { user_id: 7, locked_until: LOCK.until, locks: [LOCK], unlocks: [] }
    : { user_id: 7, locked_until: null, locks: [], unlocks: [] }
  let accounts: SignInAccounts = { user_id: 7, live: [ACCOUNT], history: [ACCOUNT] }
  let sessions: SignInSessions = { user_id: 7, live: opts.sessions ?? [SESSION], signed_out: [] }
  const client = {
    me: async () => ({ user_id: opts.me ?? 'u-ava', name: 'Ava', permissions: [] }),
    signInAccounts: vi.fn(async () => accounts),
    signInSessions: vi.fn(async () => sessions),
    signInLock: vi.fn(async () => lock),
    unlock: vi.fn(async (_id: number, reason: string) => {
      lock = { user_id: 7, locked_until: null, locks: [{ ...LOCK, unlocked_at: '2026-12-16T09:05:00Z' }],
        unlocks: [{ at: '2026-12-16T09:05:00Z', by_name: 'Ava', reason }] }
      return lock
    }),
    linkAccount: vi.fn(async (_id: number, issuer: string, subject: string, reason: string) => {
      const row = { ...ACCOUNT, id: 2, issuer, subject, reason, granted_by_name: 'Ava' }
      accounts = { ...accounts, live: [...accounts.live, row], history: [row, ...accounts.history] }
      return accounts
    }),
    unlinkAccount: vi.fn(async (_id: number, _aid: number, reason: string) => {
      const row = { ...ACCOUNT, revoked_at: '2026-12-16T10:00:00Z', revoked_by_name: 'Ava', revoke_reason: reason }
      accounts = { user_id: 7, live: [], history: [row] }
      return accounts
    }),
    sendPasswordLink: vi.fn(async () => ({ user_id: 7, sent_to: 'r…@demo.test', expires_at: '2026-12-16T10:30:00Z' })),
    personSignInCode: vi.fn(async () => ({ user_id: 7, ask: false, asked: true, mode: 'everyone', server_allows: true, has_email: true })),
    signOutEverywhere: vi.fn(async (_id: number, reason: string) => {
      sessions = { user_id: 7, live: [], signed_out: [{ at: '2026-12-16T10:00:00Z', by_name: 'Ava', reason, sessions: 1 }] }
      return sessions
    }),
  } as unknown as IdentityClient
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <PermissionProvider can={opts.can ?? (() => true)}><NoticeScope><UserSignInTab client={client} user={REX} /></NoticeScope></PermissionProvider>
  </QueryClientProvider>)
  return client
}

async function reason(text: string) {
  const dialog = await screen.findByRole('dialog')
  const go = within(dialog).getAllByRole('button').at(-1)!
  expect(go).toHaveAttribute('aria-disabled', 'true')  // deny: no reason, no action
  fireEvent.change(within(dialog).getByRole('textbox'), { target: { value: text } })
  const ready = within(dialog).getAllByRole('button').at(-1)!  // a new element: the disabled one wears its reason
  expect(ready).not.toHaveAttribute('aria-disabled', 'true')  // admit
  await act(async () => { fireEvent.click(ready) })
}

describe('UserSignInTab', () => {
  it('lists the accounts and links one only with a provider, an account and a reason', async () => {
    const client = setup()
    const table = await screen.findByRole('table', { name: 'Sign-in accounts' })
    expect(within(table).getByText('rex-1')).toBeInTheDocument()
    expect(screen.getByLabelText('Provider')).toHaveValue(ISSUER)  // the provider already used: filled in
    const link = screen.getByRole('button', { name: 'Link account' })
    fireEvent.change(screen.getByLabelText('Account'), { target: { value: 'rex-2' } })
    expect(link).toHaveAttribute('aria-disabled', 'true')  // deny: no reason yet
    fireEvent.change(screen.getByLabelText('Reason for linking'), { target: { value: 'second laptop' } })
    const ready = screen.getByRole('button', { name: 'Link account' })
    expect(ready).not.toHaveAttribute('aria-disabled', 'true')
    await act(async () => { fireEvent.click(ready) })
    expect(client.linkAccount).toHaveBeenCalledWith(7, ISSUER, 'rex-2', 'second laptop')  // admit
  })
  it('unlinks through a reason and keeps the account in the history', async () => {
    const client = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Unlink' }))
    await reason('lost phone')
    expect(client.unlinkAccount).toHaveBeenCalledWith(7, 1, 'lost phone', true)  // signs out too, by default
    await waitFor(() => expect(screen.getByRole('table', { name: 'Account history' })).toHaveTextContent(/Unlinked .* · Ava — lost phone/))
  })
  it('unticking "Also sign out everywhere" unlinks only', async () => {
    const client = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Unlink' }))
    const box = await screen.findByRole('checkbox', { name: /Also sign out everywhere/ })
    expect(box).toBeChecked()
    fireEvent.click(box)
    await reason('renamed at the provider')
    expect(client.unlinkAccount).toHaveBeenCalledWith(7, 1, 'renamed at the provider', false)
  })
  it('without the sessions key the choice is not offered, and the dialog says the sessions stay', async () => {
    const client = setup({ can: (k) => k === 'identity.users.sign_in' })
    fireEvent.click(await screen.findByRole('button', { name: 'Unlink' }))
    expect(await screen.findByText(/Sessions already open stay/)).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).toBeNull()
    await reason('lost phone')
    expect(client.unlinkAccount).toHaveBeenCalledWith(7, 1, 'lost phone', false)
  })
  it('"Sign out everywhere" is disabled with why while the person is not signed in anywhere', async () => {
    setup({ sessions: [] })
    expect(await screen.findByText('Not signed in anywhere')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sign out everywhere' })).toHaveAttribute('aria-disabled', 'true')
  })
  it('signs the person out everywhere through a reason, and says who did it and why', async () => {
    const client = setup()
    const live = await screen.findByRole('table', { name: 'Live sessions' })
    expect(live).toHaveTextContent('10.10.1.9')
    fireEvent.click(screen.getByRole('button', { name: 'Sign out everywhere' }))
    await reason('laptop stolen')
    expect(client.signOutEverywhere).toHaveBeenCalledWith(7, 'laptop stolen')
    await waitFor(() => expect(screen.getByRole('table', { name: 'Signed out by an administrator' })).toHaveTextContent(/Ava.*laptop stolen.*1/))
  })
  it('on your own record every change is disabled with why', async () => {
    setup({ me: 'u-rex' })
    await screen.findByRole('table', { name: 'Sign-in accounts' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Unlink' })).toHaveAttribute('aria-disabled', 'true'))
    expect(screen.getByRole('button', { name: 'Link account' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('button', { name: 'Sign out everywhere' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getAllByText(/You cannot change your own sign-in/).length).toBeGreaterThan(0)
  })
  it('Unlock is disabled with why while the person is not locked', async () => {
    const client = setup()
    expect(await screen.findByText('Not locked')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Unlock' })).toHaveAttribute('aria-disabled', 'true')  // deny
    expect(client.unlock).not.toHaveBeenCalled()
  })
  it('unlocks a locked person through a reason, and says who did it and why', async () => {
    const client = setup({ locked: true })
    expect(await screen.findByText(/^Locked until /)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }))
    await reason('called the help desk')
    expect(client.unlock).toHaveBeenCalledWith(7, 'called the help desk')  // admit
    expect(await screen.findByText('Rex Reader is unlocked and can sign in again now.')).toBeInTheDocument()  // the toast
    await waitFor(() => expect(screen.getByText('Not locked')).toBeInTheDocument())
    expect(screen.getByRole('table', { name: 'Unlocked by an administrator' })).toHaveTextContent(/Ava.*called the help desk/)
  })
  it('while the person is locked the Lockout section comes first, else last', async () => {
    setup({ locked: true })
    await screen.findByText(/^Locked until /)
    const order = () => screen.getAllByRole('heading').map((h) => h.textContent)
    await waitFor(() => expect(order()[0]).toBe('Lockout'))
    cleanup()
    setup()
    await screen.findByText('Not locked')
    expect(order()[0]).not.toBe('Lockout')
    expect(order()).toContain('Lockout')
  })
  it('on your own record Unlock is disabled with why', async () => {
    setup({ me: 'u-rex', locked: true })
    expect(await screen.findByText(/^Locked until /)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Unlock' })).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getAllByText(/You cannot unlock yourself/).length).toBeGreaterThan(0)
  })
  it('the lockout shows only with identity.users.unlock (only where the provider is hosted)', async () => {
    const client = setup({ can: (k) => k !== 'identity.users.unlock' })
    await screen.findByRole('table', { name: 'Sign-in accounts' })
    expect(screen.queryByText('Lockout')).not.toBeInTheDocument()  // deny
    expect(client.signInLock).not.toHaveBeenCalled()
  })
  it('sends a password link through a reason and says where it went', async () => {
    const client = setup()
    fireEvent.click(await screen.findByRole('button', { name: 'Send a password link' }))
    await reason('new starter')
    expect(client.sendPasswordLink).toHaveBeenCalledWith(7, 'new starter')  // admit
    // where the eye is (the toast) and in the section: the same words twice
    await waitFor(() => expect(screen.getAllByText(/^Sent to r…@demo\.test\. It works once, until /)).toHaveLength(2))
    expect(screen.queryByText('Done')).toBeNull()
  })
  it('on your own record the password link is disabled with why', async () => {
    const client = setup({ me: 'u-rex' })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Send a password link' })).toHaveAttribute('aria-disabled', 'true'))  // deny
    fireEvent.click(screen.getByRole('button', { name: 'Send a password link' }))  // says why, opens nothing
    expect(screen.queryByRole('dialog', { name: /Send Rex Reader a password link/ })).toBeNull()
    expect(client.sendPasswordLink).not.toHaveBeenCalled()
    expect(screen.getAllByText(/You cannot send yourself a password link/).length).toBeGreaterThan(0)
  })
  it('the password link shows only with identity.users.password_link', async () => {
    setup({ can: (k) => k !== 'identity.users.password_link' })
    await screen.findByRole('table', { name: 'Sign-in accounts' })
    expect(screen.queryByRole('button', { name: 'Send a password link' })).toBeNull()  // deny
  })
  it('each part shows only with its own key', async () => {
    const client = setup({ can: (k) => k === 'identity.users.sessions' })
    expect(await screen.findByRole('table', { name: 'Live sessions' })).toBeInTheDocument()  // admit
    expect(screen.queryByRole('table', { name: 'Sign-in accounts' })).toBeNull()  // deny
    expect(client.signInAccounts).not.toHaveBeenCalled()
  })
})
