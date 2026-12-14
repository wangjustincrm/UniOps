import { createContext, useCallback, useContext, type ReactNode, type SyntheticEvent } from 'react'
import { useOptionalTabStoreApi } from './TabStoreContext'

/**
 * Unsaved changes of a form tab (PORTAL.md UI-TAB-002, ISS-0392).
 *
 * TabHost renders every page tab inside a TabPane. For a route with
 * `guardUnsaved` the pane watches the user's edits (input / change events,
 * caught on the way down so a field in a portal counts too) and marks the
 * tab dirty on the first one. TabBar then asks before closing it and the
 * store does not evict it. The pages need no code of their own: replacing the
 * tab on save or cancel (useReplaceTab / useBackTab) drops the mark with the
 * old tab, and a page that keeps its tab open after a save calls
 * useTabSaved().
 */
const TabKeyContext = createContext<string | null>(null)

const NOT_A_VALUE = new Set(['button', 'submit', 'reset', 'image', 'hidden'])

/** A field whose change is an edit of the document in the tab. */
function isEdit(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  if (target.closest('[data-unsaved-ignore]')) return false
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true
  if (target instanceof HTMLInputElement) return !NOT_A_VALUE.has(target.type)
  return target.isContentEditable === true
}

export function TabPane({ tabKey, guardUnsaved, className, children }: {
  tabKey: string
  guardUnsaved?: boolean
  className?: string
  children: ReactNode
}) {
  const api = useOptionalTabStoreApi()
  const onEdit = useCallback((e: SyntheticEvent) => {
    if (!guardUnsaved || !api || !isEdit(e.target)) return
    const tab = api.getState().tabs.find((t) => t.key === tabKey)
    if (!tab || tab.dirty) return
    // After the page has handled this edit, not during it: a store update in
    // the middle of the event re-renders the page before its own onChange
    // runs, and a controlled field then loses the first key typed (seen on the
    // EPMS New PR line description, 14/12).
    setTimeout(() => api.getState().setDirty(tabKey, true), 0)
  }, [api, guardUnsaved, tabKey])
  return (
    <TabKeyContext.Provider value={tabKey}>
      <div className={className} onInputCapture={onEdit} onChangeCapture={onEdit}>
        {children}
      </div>
    </TabKeyContext.Provider>
  )
}

/**
 * For a form page that stays open after a successful save, or that hands its
 * form on (Booking: back to My Bookings, another room): clears the tab's
 * unsaved mark. Outside a tab (iframe embed) it does nothing.
 */
export function useTabSaved(): () => void {
  const api = useOptionalTabStoreApi()
  const key = useContext(TabKeyContext)
  return useCallback(() => {
    if (api && key) api.getState().setDirty(key, false)
  }, [api, key])
}
