import { createHttpClient, createIdentityClient, IMPERSONATION_HEADER, type IdentityMe } from '@uniops/base-ui'
import { currentImpersonation, currentNetwork, currentPerson, NETWORKS } from './devIdentity'

/** The demo backend, under /api/v1 (same origin: Vite's proxy). Until P1.3 (OIDC): the person picked rides in a header,
 *  and so does the address picked in "Network (demo)" (none: the real one), and a live Login-as session. */
export const api = createHttpClient('/api/v1', {
  headers: (): Record<string, string> => {
    const p = currentPerson()
    const ip = NETWORKS.find((n) => n.value === currentNetwork())?.ip
    const session = currentImpersonation()
    return { ...(p ? { 'X-Demo-User': p } : {}), ...(ip ? { 'X-Demo-Client-IP': ip } : {}),
      ...(session ? { [IMPERSONATION_HEADER]: session } : {}) }
  },
})

export type Me = IdentityMe

/** The base's identity screens (Users / Roles) on this backend. */
export const identity = createIdentityClient(api)
