import { useMemo, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'
import { TabBackLink, useBackTab, useTabTitle } from '@uniops/shell'
import { RecordContainerContext, useCan, type RecordContainer } from '@/platform-ui'
import { backOf } from './backLinks'
import { useModuleRoutes } from './moduleRoutesContext'

const HOME = { path: '/home', title: 'Home' }

/** A record's own tab (/orders/:id, /items/:code, /lots/:lot): its record view as a page, with "← Back to …" —
 *  to the tab that opened it, else its list — which closes this tab and goes there (the shell's TabBackLink /
 *  useBackTab, as in EPMS); the tab's title is the record's name once it is read. */
export function RecordRoute({ list, title, children }: { list: { path: string; title: string }; title?: string; children: (close: () => void) => ReactNode }) {
  const routes = useModuleRoutes()
  const { pathname } = useLocation()
  // Its list only for whom may open it (app/routes `perm`): an Item opened from a link by a Viewer goes back Home, not
  // to "no access" (user 2026-12-23: Items is an operations page).
  const listPerm = (routes.find((r) => r.path === list.path) as { perm?: string } | undefined)?.perm
  const mayList = useCan(listPerm ?? '') || !listPerm
  const back = backOf(pathname) ?? (mayList ? list : HOME)
  const goBack = useBackTab(routes)
  useTabTitle(routes, title)
  const container = useMemo<RecordContainer>(() => ({
    kind: 'tab',
    close: () => goBack(back.path),
    back: <TabBackLink routes={routes} to={back.path} className="text-primary-700 hover:underline">← Back to {back.title}</TabBackLink>,
  }), [back.path, back.title, goBack, routes])
  return <RecordContainerContext.Provider value={container}>{children(container.close)}</RecordContainerContext.Provider>
}
