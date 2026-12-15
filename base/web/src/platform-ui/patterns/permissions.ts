import { createContext, useContext } from 'react'

// The business code decides who may do what (permission matrix, the
// system_admin rule, ...) and passes one function in. Nothing here knows a
// permission key.
export type Can = (key: string) => boolean

/** Why a key does not count although the person holds it elsewhere (e.g. "Available only from the intranet; this
 *  connection came from 203.0.113.9."), or null: not held at all. The app derives it from what its server says. */
export type WhyNot = (key: string) => string | null

export const PermissionContext = createContext<Can>(() => false)
export const WhyNotContext = createContext<WhyNot>(() => null)

export function useCan(key: string | undefined): boolean {
  const can = useContext(PermissionContext)
  return key === undefined ? true : can(key)
}

/** The reason a key is missing here, if the app gave one (null otherwise, and for a key that counts). */
export function useWhyNot(key: string | undefined): string | null {
  const can = useContext(PermissionContext)
  const whyNot = useContext(WhyNotContext)
  return key === undefined || can(key) ? null : whyNot(key)
}
