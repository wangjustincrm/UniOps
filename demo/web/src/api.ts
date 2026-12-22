import { createIdentityClient, createSessionClients, createTasksClient, createSessionStore, startState, type IdentityMe } from '@uniops/base-ui'
import { currentNetwork, NETWORKS } from './devNetwork'
import { devHeaders } from './devPerson'

/** Who is signed in (P1.3): the server's session (a cookie the page never sees). Its state comes from the server's
 *  answers (a 401 signs the page out); the app reads only while signed in. Back from the provider's sign-out
 *  (/signed-out, registered with it): "You signed out" at once. */
export const session = createSessionStore(startState())

/** The demo backend, under /api/v1 (same origin: nginx, or Vite). The address picked in "Network (demo)" rides in a
 *  header (none: the real one); the server ignores it unless it says otherwise (devNetwork.ts). With the dev header
 *  (devPerson.ts), the person picked and a Login-as session ride in headers too. */
const clients = createSessionClients('/api/v1', session, {
  headers: (): Record<string, string> => {
    const ip = NETWORKS.find((n) => n.value === currentNetwork())?.ip
    return { ...devHeaders(), ...(ip ? { 'X-Demo-Client-IP': ip } : {}) }
  },
})
export const api = clients.http

export type Me = IdentityMe

/** The base's identity screens (Users / Roles) on this backend. */
export const identity = createIdentityClient(api)
/** The same, for polls (the Login-as banner's every 30 s): they never keep an idle session alive. */
export const identityPolls = createIdentityClient(clients.background)
/** My tasks' count beside the menu entry (every minute): a poll, so it never keeps an idle session alive either. */
export const taskPolls = createTasksClient(clients.background)
