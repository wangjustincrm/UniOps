// DEV ONLY, replaced by OIDC sign-in in P1.3: the demo's seeded people (demo_app/seed.py), picked in the header. No
// password, no session. The pick only says who: what each one may do is their roles in the database (Users / Roles).
export const PEOPLE = [
  { login: 'ava', name: 'Ava Admin', note: 'administrator' },
  { login: 'ivy', name: 'Ivy Impersonator', note: 'administrator who may log in as others' },
  { login: 'ray', name: 'Ray Reader', note: 'contacts reader' },
  { login: 'tom', name: 'Tom Toronto', note: 'contacts reader through North' },
  { login: 'eve', name: 'Eve Editor', note: 'contacts editor in East: edits active contacts only' },
  { login: 'sam', name: 'Sam Seasonal', note: 'Ontario desk, Quebec cover for a week, edits from the intranet' },
  { login: 'max', name: 'Max Manager', note: "Toronto's manager: sees his team's contacts" },
  { login: 'rita', name: 'Rita Regional', note: "in East: sees the companies of her unit's region (Quebec)" },
  { login: 'fay', name: 'Fay Fields', note: 'field delegate: Phone hidden; sets field levels, grants, logs in as others' },
  { login: 'ada', name: 'Ada Auditor', note: 'auditor: every change and request in the audit log, nothing else' },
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
  keepImpersonation(null)  // a session is the person's who started it
}

// Login-as (P1.1b slice 4): the live session's id, sent in X-Impersonation until it ends, and the person's Users id
// (where "End this session" returns: ux §7 M3). Per browser tab (sessionStorage). Started, ended (End, or the server's
// "ended" answer): SESSION_EVENT, on which the app reads everything again (App.tsx).
const IMP_KEY = 'demo-impersonation'
const IMP_TARGET_KEY = 'demo-impersonation-target'
export const SESSION_EVENT = 'demo-impersonation'
export function currentImpersonation(): string | null {
  return sessionStorage.getItem(IMP_KEY)
}
export function impersonationTarget(): number | null {
  const id = Number(sessionStorage.getItem(IMP_TARGET_KEY))
  return Number.isInteger(id) && id > 0 ? id : null
}
export function keepImpersonation(id: string | null, targetId?: number): void {
  if (id) sessionStorage.setItem(IMP_KEY, id)
  else sessionStorage.removeItem(IMP_KEY)
  if (id && targetId) sessionStorage.setItem(IMP_TARGET_KEY, String(targetId))
  else sessionStorage.removeItem(IMP_TARGET_KEY)
  window.dispatchEvent(new Event(SESSION_EVENT))
}

// DEV ONLY: the address the demo backend takes the request to come from (X-Demo-Client-IP: P1.1b §10), so one browser
// tries the intranet and the outside. PLACEHOLDERS matching dev.sh's NETWORK_ZONES (intranet=10.10.0.0/16), nothing
// real. "Real address": no header, the backend sees this browser through Vite (a trusted proxy in dev.sh).
export const NETWORKS = [
  { value: 'intranet', ip: '10.10.1.5', label: 'Intranet (10.10.1.5)' },
  { value: 'outside', ip: '203.0.113.9', label: 'Outside (203.0.113.9)' },
  { value: 'real', ip: null, label: 'Real address (as the server sees it)' },
] as const
export type DemoNetwork = (typeof NETWORKS)[number]['value']

const NET_KEY = 'demo-network'
export function currentNetwork(): DemoNetwork {
  const v = localStorage.getItem(NET_KEY)
  return NETWORKS.some((n) => n.value === v) ? (v as DemoNetwork) : 'intranet'
}
export function pickNetwork(n: DemoNetwork): void {
  localStorage.setItem(NET_KEY, n)
}
