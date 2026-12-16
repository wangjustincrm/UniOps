import { createContext, useContext, type ReactNode } from 'react'
import { EmptyState } from '../primitives/States'

/** A list page whose open record is in its address (UX round 4 M2): `/contacts` is the list, `/contacts/42` the same
 *  page with contact 42 open. The shell gives it to a page declared with `record` (one tab for the list and its
 *  records: the address changes, the page stays mounted). */
export interface RecordRoute { base: string; param: string }

/** The record the address names (its id as written, undefined on the list itself) and how to change it: `go(id)` opens
 *  one, `go(null)` goes back to the list; the list's query (?…) is kept. */
export interface RecordAddress { id: string | undefined; go: (id: number | string | null) => void }

/** Given by the shell (shell/RecordRouteProvider, inside the router; a pattern does not import the router). */
export const RecordRouteContext = createContext<RecordAddress | null>(null)

/** Null outside a record route (a list in a dialog, a test without the shell): the record is then not in the address. */
export const useRecordRoute = () => useContext(RecordRouteContext)

/** The one answer for a record one may not see and one that does not exist (the API's single 404), and for an
 *  address the app does not have: never a silent Home. */
export function NotFoundPage({ action }: { action?: ReactNode }) {
  return (
    <EmptyState title="Not found, or you cannot see this"
      description="The address may be wrong, the record may have been removed, or your access does not include it."
      action={action} />
  )
}
