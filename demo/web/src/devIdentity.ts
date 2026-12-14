// DEV ONLY, replaced by OIDC sign-in in P1.3: the demo's seeded people (demo_app/seed.py), picked in the header. No
// password, no session. The pick only says who: what each one may do is their roles in the database (Users / Roles).
export const PEOPLE = [
  { login: 'ava', name: 'Ava Admin', note: 'administrator' },
  { login: 'ray', name: 'Ray Reader', note: 'contacts reader' },
  { login: 'nia', name: 'Nia Nobody', note: 'no roles' },
] as const
export type Login = (typeof PEOPLE)[number]['login']

const KEY = 'demo-person'
export function currentPerson(): Login | null {
  const v = localStorage.getItem(KEY)
  return PEOPLE.some((p) => p.login === v) ? (v as Login) : null
}
export function pickPerson(login: Login): void {
  localStorage.setItem(KEY, login)
}
