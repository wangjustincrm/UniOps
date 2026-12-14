// PHASE 0 ONLY, replaced by the base's login in phase 1: the demo's three made-up people (demo_app/dev_identity.py),
// picked in the header. No password, no session.
export const PEOPLE = [
  { login: 'ava', name: 'Ava Admin', note: 'views and manages contacts' },
  { login: 'ray', name: 'Ray Reader', note: 'views contacts only' },
  { login: 'nia', name: 'Nia Nobody', note: 'no access' },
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
