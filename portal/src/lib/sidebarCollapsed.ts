import { useSyncExternalStore } from 'react'

/**
 * Portal sidebar collapsed state (PORTAL.md PL-003): shared by every Portal
 * page while the app is open, so moving between pages keeps it, but it is NOT
 * remembered across page loads — a reload starts expanded. (The shell's
 * useSidebarCollapsed keeps it in localStorage, which PL-003 does not want.)
 */
let collapsed = false
const listeners = new Set<() => void>()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export function usePortalSidebarCollapsed(): [boolean, () => void] {
  const value = useSyncExternalStore(subscribe, () => collapsed, () => false)
  const toggle = () => {
    collapsed = !collapsed
    listeners.forEach((l) => l())
  }
  return [value, toggle]
}
