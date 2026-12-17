// DEV ONLY, until the UniOps provider exists (docs/design/identity-provider.md): with the dev header the page names
// the person in X-Demo-User, with no password and no session. The server says it runs so by answering
// GET /api/v1/dev/people (with the sign-in that route is not there); only then does the page offer the picker and send
// the header. What each person may do is still their roles in the database (Users / Roles).
export interface DevPerson { login: string; name: string }

/** The people the server offers, or null where it signs in for real (any answer but a 200 list). Plain fetch: not the
 *  session's clients, so a refusal here never changes the session's state. */
export async function devPeople(): Promise<DevPerson[] | null> {
  try {
    const res = await fetch('/api/v1/dev/people', { credentials: 'same-origin' })
    if (!res.ok) return null
    const body: unknown = await res.json()
    return Array.isArray(body) ? (body as DevPerson[]) : null
  } catch {
    return null
  }
}

// Set once the server has said (App): until then, and with the sign-in, no header is sent.
let devMode = false
export function setDevMode(on: boolean): void { devMode = on }

const KEY = 'demo-person'
export function currentPerson(): string | null {
  return localStorage.getItem(KEY)
}
export function pickPerson(login: string | null): void {
  if (login) localStorage.setItem(KEY, login)
  else localStorage.removeItem(KEY)
  keepImpersonation(null)  // a Login-as session is the person's who started it
}

// Login-as with the dev header (P1.1b slice 4): the session's id rides in X-Impersonation until it ends (with the
// sign-in it rides on the session instead, and nothing is kept here). Per browser tab (sessionStorage).
const IMP_KEY = 'demo-impersonation'
export function keepImpersonation(id: string | null): void {
  if (id && devMode) sessionStorage.setItem(IMP_KEY, id)
  else sessionStorage.removeItem(IMP_KEY)
}

/** The dev header's request headers: none unless the server runs with it. */
export function devHeaders(): Record<string, string> {
  if (!devMode) return {}
  const person = currentPerson()
  const imp = sessionStorage.getItem(IMP_KEY)
  return { ...(person ? { 'X-Demo-User': person } : {}), ...(imp ? { 'X-Impersonation': imp } : {}) }
}
