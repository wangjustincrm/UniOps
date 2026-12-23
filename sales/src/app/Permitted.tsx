import type { ReactNode } from 'react'
import { EmptyState, useCan } from '@/platform-ui'

/** A page's route: the page for whom holds its permission (app/routes), else this — an address typed, a tab kept from
 *  before, an old address or a Task Inbox link (each lands on a route) never opens a page its menu item is hidden from.
 *  The server refuses its data anyway; this says why instead of a page of errors. */
export function Permitted({ perm, children }: { perm: string; children: ReactNode }) {
  return useCan(perm) ? <>{children}</> : <NotPermitted />
}

export function NotPermitted() {
  return (
    <EmptyState title="You don't have access to this page"
      description="Your Sales roles do not include it. Ask an administrator if you need it (Portal → Access Control)." />
  )
}
