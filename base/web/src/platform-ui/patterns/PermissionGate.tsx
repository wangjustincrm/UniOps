import type { ReactNode } from 'react'
import { PermissionContext, WhyNotContext, useCan, type Can, type WhyNot } from './permissions'

const NO_REASON: WhyNot = () => null

/** `whyNot`: why a key the person holds elsewhere does not count here (a network zone); the controls say it. */
export function PermissionProvider({ can, whyNot = NO_REASON, children }: { can: Can; whyNot?: WhyNot; children: ReactNode }) {
  return (
    <PermissionContext.Provider value={can}>
      <WhyNotContext.Provider value={whyNot}>{children}</WhyNotContext.Provider>
    </PermissionContext.Provider>
  )
}

export function PermissionGate({
  permission,
  fallback = null,
  children,
}: {
  permission: string
  fallback?: ReactNode
  children: ReactNode
}) {
  return useCan(permission) ? <>{children}</> : <>{fallback}</>
}
