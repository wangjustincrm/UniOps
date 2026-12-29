import type { ReactNode } from 'react'
import type { RouteDef, TabSpec } from '@uniops/shell'
import type { Can, WhyNot } from '../patterns/permissions'
import { RecordRouteProvider } from './RecordRouteProvider'

/** One page of a module, declared once: the shell builds its menu entry, its route and its tab from it.
 *
 *  - `permission` gates both the menu entry and the page itself: a person without it does not see the entry, and an
 *    address typed or bookmarked by hand shows "no access" instead of the page.
 *  - `nav: false` keeps a page out of the menu (a record's own page, reached from its references).
 *  - `key: 'param'` gives one tab per value of `param` (a record page: `/contacts/:id`); the default is one tab for the
 *    route. `title` may be a function of the route's params for such a page. */
export interface ShellPage {
  path: string
  label: string
  /** A lucide icon name ('Users'), for the menu and the tab. */
  icon?: string
  permission?: string
  /** Keys the page needs as well as `permission`, every one (a report that reads with two keys). */
  alsoNeeds?: string[]
  element: ReactNode
  /** The menu's group heading; consecutive pages with the same section are listed under it. */
  section?: string
  nav?: boolean
  key?: 'static' | 'param'
  param?: string
  title?: TabSpec['title']
  /** The page initialises itself from its query string (see TabSpec.reloadOnQuery). */
  reloadOnQuery?: boolean
  /** A list whose open record is in the address (UX round 4 M2): `record: 'id'` makes `/contacts/:id` the same page and
   *  tab as `/contacts`, with that record open (a ListPage / CrudPage reads it: useRecordRoute). */
  record?: string
  /** A number beside the menu entry (My tasks: the person's own overdue and due today); 0 or none: nothing shown.
   *  `countLabel` says what it counts, for a screen reader and the tooltip ("due or overdue"). */
  count?: number
  countLabel?: string
  /** `landing: false`: "/" and the pinned first tab skip it while another page is open to the person (My tasks, for
   *  everyone: who has other pages still starts on their first one). */
  landing?: boolean
}

/** The route of a page: its path, and with `record` an optional record segment after it. */
export const routePath = (p: ShellPage) => (p.record ? `${p.path}/:${p.record}?` : p.path)

/** A menu entry: what the side nav lists. `disabledReason`: shown, not followed (a page the person holds elsewhere: a
 *  network zone), with why. */
export interface NavEntry { label: string; href: string; icon?: string; section?: string; disabledReason?: string; count?: number; countLabel?: string; landing?: false }

/** The pages as the shell's route table (one tab spec per page). */
export function routesOf(pages: ShellPage[]): RouteDef[] {
  return pages.map((p) => ({
    path: routePath(p),
    element: p.record ? <RecordRouteProvider route={{ base: p.path, param: p.record }}>{p.element}</RecordRouteProvider> : p.element,
    tab: {
      title: p.title ?? p.label,
      icon: p.icon,
      keyStrategy: p.key ?? 'static',
      ...(p.key === 'param' ? { paramName: p.param } : {}),
      ...(p.reloadOnQuery ? { reloadOnQuery: true } : {}),
    },
  }))
}

/** The first key of the page this person lacks (`permission`, then `alsoNeeds`), or null: they may open it. */
export function missingKey(p: Pick<ShellPage, 'permission' | 'alsoNeeds'>, can: Can): string | null {
  return [p.permission, ...(p.alsoNeeds ?? [])].find((k): k is string => !!k && !can(k)) ?? null
}

/** The menu this person sees: the pages in the menu whose permission they hold, in declared order; with `whyNot`, a
 *  page they hold elsewhere too, disabled with the reason (P1.1b N3). */
export function navOf(pages: ShellPage[], can: Can, whyNot: WhyNot = () => null): NavEntry[] {
  return pages.flatMap((p) => {
    if (p.nav === false) return []
    const entry: NavEntry = { label: p.label, href: p.path, icon: p.icon, section: p.section,
      ...(p.count ? { count: p.count, countLabel: p.countLabel } : {}), ...(p.landing === false ? { landing: false as const } : {}) }
    const missing = missingKey(p, can)
    if (missing === null) return [entry]
    const reason = whyNot(missing)
    return reason ? [{ ...entry, disabledReason: reason }] : []
  })
}

/** Every page whose permission is not held renders `denied` in its place (the menu already hides it; this covers an
 *  address opened directly). */
export function gatePages(pages: ShellPage[], can: Can, denied: (page: ShellPage) => ReactNode): ShellPage[] {
  return pages.map((p) => (missingKey(p, can) === null ? p : { ...p, element: denied(p) }))
}
