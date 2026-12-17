import { expect, it } from 'vitest'
import { galleryIdentity as c } from './identityMemory'

// The gallery's Sign-in tab answers with the identity service's rules: a refusal and an admission for each.
const code = (p: Promise<unknown>) => p.then(() => 'ok', (e: { body: { error: { code: string } } }) => e.body.error.code)

it('your own sign-in is refused, and so is a person holding a key you lack; Dana is yours to change', async () => {
  expect(await code(c.linkAccount(1, 'https://sign-in.example.com', 'me-again', 'Test'))).toBe('sign_in.self')
  expect(await code(c.signOutEverywhere(3, 'Test'))).toBe('sign_in.escalation')     // Sam holds books.close
  expect(await code(c.linkAccount(2, 'https://sign-in.example.com', 'dana.clarke', 'Test'))).toBe('sign_in.account_taken')
  expect(await code(c.linkAccount(2, 'https://sign-in.example.com', 'dana.tablet', ''))).toBe('sign_in.reason_required')
  expect(await code(c.linkAccount(2, 'https://sign-in.example.com', 'dana.tablet', 'A tablet account'))).toBe('ok')
  expect((await c.signInAccounts(2)).live.map((a) => a.subject)).toContain('dana.tablet')
})

it('Unlink with "Also sign out everywhere" ends the live sessions and lists it; without it they stay', async () => {
  const before = await c.signInSessions(2)
  expect(before.live.length).toBeGreaterThan(0)
  const tablet = (await c.signInAccounts(2)).live.find((a) => a.subject === 'dana.tablet')!
  await c.unlinkAccount(2, tablet.id, 'Tablet returned', false)
  expect((await c.signInSessions(2)).live.length).toBe(before.live.length)          // not asked: sessions stay
  const main = (await c.signInAccounts(2)).live[0]
  await c.unlinkAccount(2, main.id, 'Suspected stolen', true)
  const after = await c.signInSessions(2)
  expect(after.live).toEqual([])
  expect(after.signed_out[0]).toEqual(expect.objectContaining({ by_name: 'You (gallery)', reason: 'Suspected stolen', sessions: before.live.length }))
  expect((await c.signInAccounts(2)).history.find((a) => a.id === main.id)?.revoke_reason).toBe('Suspected stolen')
})
