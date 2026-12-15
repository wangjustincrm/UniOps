import { createHttpClient, createIdentityClient } from '@uniops/base-ui'
import { currentPerson } from './devIdentity'

/** The demo backend, under /api/v1 (same origin: Vite's proxy). Until P1.3 (OIDC): the person picked rides in a header. */
export const api = createHttpClient('/api/v1', {
  headers: (): Record<string, string> => {
    const p = currentPerson()
    return p ? { 'X-Demo-User': p } : {}
  },
})

export interface Me { user_id: string; name: string; permissions: string[] }

/** The base's identity screens (Users / Roles) on this backend. */
export const identity = createIdentityClient(api)
