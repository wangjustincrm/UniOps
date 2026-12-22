import { useEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { useTabStoreApi } from './TabStoreContext'
import { deriveTabMeta, resolveRoute } from './routeTable'
import type { RouteDef, TabMeta } from './types'

/** Key prefix of the tab a URL that matches no route opens (UI-TAB-004). */
export const NO_MATCH_TAB_PREFIX = '__nomatch__:'

/** The tab for a URL that matches no route: it shows "No route matched"
 *  (RouteRenderer's catch-all) instead of leaving the last page on screen.
 *  "/" is left alone: each module sends its root to its home page itself. */
export function noMatchTabMeta(routes: RouteDef[], pathname: string, search = ''): TabMeta | null {
  if (pathname === '/' || resolveRoute(routes, pathname)) return null
  return {
    key: NO_MATCH_TAB_PREFIX + pathname,
    title: 'Not found',
    kind: 'page',
    path: pathname + search,
    icon: 'AlertCircle',
    pinned: false,
    closable: true,
  }
}

export function TabRouterSync({ routes }: { routes: RouteDef[] }) {
  const api = useTabStoreApi()
  const { pathname, search } = useLocation()

  useEffect(() => {
    // A route without a tab (e.g. a print page) is still left alone; only a
    // URL that matches NO route gets the "Not found" tab (ISS-0420 A23).
    const meta = deriveTabMeta(routes, pathname, search) ?? noMatchTabMeta(routes, pathname, search)
    if (!meta) return
    if (api.getState().activeKey === meta.key) {
      // Same tab, but the URL (e.g. its query string) may have changed in place
      // — keep its pinned location in sync so query params reach the page.
      api.getState().setTabPath(meta.key, meta.path!)
      return
    }
    // A deep link into an open reloadOnQuery tab (Create PO on a PR while a New
    // PO tab is open) carries a query that tab is not showing: point the tab at
    // it before focusing, or the old form stays on screen (ISS-0150).
    const open = api.getState().tabs.find((t) => t.key === meta.key)
    if (open?.reloadOnQuery && open.path !== meta.path) api.getState().setTabPath(meta.key, meta.path!)
    api.getState().openTab(meta) // openTab dedups → focus or create
  }, [pathname, search, routes, api])

  return null
}
