import { createContext, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { TabHost, TabRouterSync, TabStoreProvider, deriveTabMeta, useTabStore, useTabStoreApi, type RouteDef } from '@uniops/shell'
import { NotFoundPage } from '../patterns/recordRoute'
import { Button } from '../primitives/shell'
import { ArrowLeft, ChevronDown, ChevronLeft, ChevronRight, Lock, LogOut, Menu } from 'lucide-react'
import { cn } from '../lib/cn'
import type { Can, WhyNot } from '../patterns/permissions'
import { PermissionProvider } from '../patterns/PermissionGate'
import { ViewsProvider } from '../patterns/ViewsProvider'
import { OpenRecordProvider } from '../patterns/OpenRecordProvider'
import type { ViewsClient } from '../resource/viewsApi'
import { DisabledReason, TourManager } from '../help'
import { AppTabBar } from './AppTabBar'
import { gatePages, missingKey, navOf, routePath, routesOf, type NavEntry, type ShellPage } from './pages'
import { useRecoverFailedQueries } from './recoverFailedQueries'
import { tabIcon } from './tabIcon'
import { withTabActivity } from './tabRoutes'
import { tabSession } from './tabSession'
import { BREAKPOINTS, useMediaQuery } from '../primitives/useResponsive'

// The app's frame (from the first module's AppLayout, made generic): a side nav built from the module's pages and
// filtered by permission, the tab host (keep-alive pages, one Router: see the shell's TabHost), the tab bar, the header
// with the person's menu, and the providers every page expects. An app declares its pages once (ShellPage) and hands
// in who the person is and what they may do; how they signed in is the app's business (phase 1: the base's login).

/** The shell's own cap closes the least recently used page tab, lists too, with no word (15 by default): set out of
 *  reach. The tab bar keeps its own cap on record tabs only, said with Reopen (user 2026-11-27). */
const SHELL_TAB_CAP = 500

/** What the person may do, as the app knows it. Until 'ready' the shell shows no page (a missing permission list must
 *  never read as "no access"). */
export type ShellAccess =
  | { status: 'loading' }
  /** The permission list could not be read. `unreachable`: the browser never reached the server (network, VPN). */
  | { status: 'error'; message?: string; unreachable?: boolean; retry?: () => void; retrying?: boolean }
  /** The app stops here with its own words (signed out, an inactive account, a sign-in that could not be renewed). */
  | { status: 'blocked'; title: string; detail?: ReactNode; action?: { label: string; href?: string; onClick?: () => void } }
  /** `whyNot`: why a key the person holds elsewhere does not count here (a network zone): its pages are listed
   *  disabled with it, its actions say it. */
  | { status: 'ready'; can: Can; whyNot?: WhyNot }

export interface ShellUser { id?: string; name: string; /** What goes under the name (a role; may be several lines, a disclosure). */ detail?: ReactNode }
export interface ShellUserAction { label: string; onSelect: () => void; href?: string; danger?: boolean }

export interface AppShellProps {
  /** The app's name: the brand's second line, the help tour, and every "no access to …" message. */
  appName: string
  /** Where per-browser settings of this app are kept (the record-tab cap): one id per app. */
  appId: string
  pages: ShellPage[]
  access: ShellAccess
  user?: ShellUser
  /** The person's menu (header, right): e.g. Sign out. */
  userActions?: ShellUserAction[]
  /** Anything the app puts in the header, left of the person's menu. */
  headerSlot?: ReactNode
  brand?: { name: string; logoUrl?: string | null }
  /** A link at the foot of the menu and on the no-access screens (back to the portal). */
  backLink?: { href: string; label: string }
  /** The words under "You don't have access to …": how to get it. */
  noAccessHint?: ReactNode
  /** Saved views of every list (ViewsProvider), when the app has them. */
  views?: ViewsClient
  /** An address the app sends elsewhere (an old address, an inbox link): its element, or null. */
  redirect?: (pathname: string) => ReactNode | null
  /** The app's own providers inside the tab store (record navigation, help texts); it gets the route table. */
  wrap?: (children: ReactNode, routes: RouteDef[]) => ReactNode
  /** Rendered inside a frame of another app: one page, no menu, no tabs. Default: detected. */
  embedded?: boolean
  /** A band above everything, on every screen (no-access ones too), that the page cannot hide: e.g. identity's
   *  ImpersonationBanner while a Login-as session lasts. */
  banner?: ReactNode
}

/** The module's route table, for pages that need it (a record page's Back link and tab title): the routes import the
 *  pages, so the pages cannot import the routes. */
export const ShellRoutesContext = createContext<RouteDef[]>([])
export const useShellRoutes = () => useContext(ShellRoutesContext)

/** The menu this person sees (the pages they may open, in order): a home page lists them (UX round 4 M1). */
export const ShellNavContext = createContext<NavEntry[]>([])
export const useShellNav = () => useContext(ShellNavContext)

// True when rendered inside an iframe (a drill-down tab from another module): hide the chrome and render just the
// matched page.
function detectIframeEmbed(): boolean {
  try {
    return typeof window !== 'undefined' && window.self !== window.top
  } catch {
    return true
  }
}

function Centered({ children }: { children: ReactNode }) {
  return <div className="flex h-full flex-col items-center justify-center gap-3 px-4 text-center text-sm text-neutral-500">{children}</div>
}

function NoPage({ appName, page, reason }: { appName: string; page: ShellPage; reason?: string | null }) {
  return (
    // A static screen, not news: a status, never an alert announced on every render.
    <div role="status" className="py-16 text-center text-sm text-neutral-500">
      <p className="font-medium text-neutral-700">{reason ? `${page.label} is not available here.` : `You don't have access to ${page.label}.`}</p>
      <p className="mt-1">{reason ?? `Ask an administrator of ${appName} if you need it.`}</p>
    </div>
  )
}

const NO_REASON: WhyNot = () => null

/** A screen before the app (signed out, a session ended, an inactive account, a sign-in that did not work): the app's
 *  name, the words as the page's heading, and its one action as a real button (a 40 px target, the first stop of Tab).
 *  AppShell draws it for a `blocked` access; sessionAccess and signInFailedAccess give the words. */
export function BlockedScreen({ appName, brandName, access }: {
  appName: string; brandName?: string; access: Extract<ShellAccess, { status: 'blocked' }>
}) {
  const a = access.action
  const action = 'inline-flex min-h-10 items-center justify-center rounded-md bg-primary-700 px-5 text-sm font-medium text-white hover:bg-primary-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-700'
  return (
    <Centered>
      <p className="text-xs font-semibold uppercase tracking-wide text-neutral-400">{`${brandName || 'UniOps'} ${appName}`}</p>
      <h1 className="text-lg font-semibold text-neutral-800">{access.title}</h1>
      {access.detail && <div className="max-w-md">{access.detail}</div>}
      {a && (a.href
        ? <a href={a.href} className={cn(action, 'mt-2')}>{a.label}</a>
        : <button type="button" onClick={a.onClick} className={cn(action, 'mt-2')}>{a.label}</button>)}
    </Centered>
  )
}

export function AppShell(props: AppShellProps) {
  return (
    <div className="flex h-screen flex-col">
      {props.banner}
      <div className="min-h-0 flex-1"><ShellContent {...props} /></div>
    </div>
  )
}

function ShellContent(props: AppShellProps) {
  const { appName, appId, pages, access, backLink, noAccessHint, redirect } = props
  const location = useLocation()
  // Before the first render of the tab bar reads the cap (a useState initializer runs once, in this render); an appId
  // that changes later is followed by the effect.
  useState(() => tabSession.configure({ storageKey: `${appId}.recordTabCap` }))
  useEffect(() => tabSession.configure({ storageKey: `${appId}.recordTabCap` }), [appId])

  const can: Can = access.status === 'ready' ? access.can : () => false
  const whyNot: WhyNot = (access.status === 'ready' && access.whyNot) || NO_REASON
  // The pages' permission answers (and reasons), as a stable key: the route table is rebuilt only when what the person
  // may do changes.
  const granted = JSON.stringify(pages.map((p) => { const k = missingKey(p, can); return k === null ? 1 : whyNot(k) }))
  const { routes, tabRoutes, nav } = useMemo(() => {
    const gated = gatePages(pages, can, (page) => <NoPage appName={appName} page={page} reason={(() => { const k = missingKey(page, can); return k ? whyNot(k) : null })()} />)
    const r = routesOf(gated)
    return { routes: r, tabRoutes: withTabActivity(r), nav: navOf(pages, can, whyNot) }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `granted` stands for `can` and `whyNot` (new functions each render)
  }, [pages, granted, appName])
  // The entries that open: where "/" lands and the first tab (a disabled entry is only listed).
  const open = nav.filter((e) => !e.disabledReason)
  const first = open.find((e) => e.landing !== false) ?? open[0]  // where "/" lands, the pinned tab

  if (access.status === 'blocked') return <BlockedScreen appName={appName} brandName={props.brand?.name} access={access} />

  // Wait for the permission list before deciding what to show.
  if (access.status === 'loading') return <div className="flex h-full items-center justify-center text-sm text-neutral-500">Loading…</div>

  // A failed permission request must not read as "no access": with no list everything would look revoked when the
  // real cause is the browser never reaching the server (e.g. Chrome blocking the call under VPN: local network access).
  if (access.status === 'error') {
    return (
      <Centered>
        <p className="font-medium text-neutral-700">Couldn't load your {appName} permissions.</p>
        <p className="max-w-md">
          {access.unreachable
            ? "Your browser couldn't reach the server. Check your network or VPN connection; if Chrome asked about local network access for this site, allow it in Site settings."
            : `The server returned an error: ${access.message ?? 'unknown error'}`}
        </p>
        <div className="flex items-center gap-4">
          {access.retry && (
            <button type="button" onClick={access.retry} disabled={access.retrying} className="font-medium text-primary-600 hover:underline disabled:opacity-50">
              {access.retrying ? 'Retrying…' : 'Try again'}
            </button>
          )}
          {backLink && <a href={backLink.href} className="font-medium text-primary-600 hover:underline">{backLink.label}</a>}
        </div>
      </Centered>
    )
  }

  if (open.length === 0) {
    const reasons = [...new Set(nav.map((e) => e.disabledReason))]
    return (
      <Centered>
        <p>You don't have access to {appName}{reasons.length ? ' from here' : ''}.</p>
        {reasons.map((r) => <p key={r} className="max-w-md">{r}</p>)}
        {noAccessHint && <div className="max-w-md text-xs text-neutral-500">{noAccessHint}</div>}
        {backLink && <a href={backLink.href} className="font-medium text-primary-600 hover:underline">{backLink.label}</a>}
      </Centered>
    )
  }

  // "/" lands on the first page this person may see (a page with `landing: false` only when it is the one).
  if (location.pathname === '/') return <Navigate to={first.href} replace />
  const elsewhere = redirect?.(location.pathname)
  if (elsewhere) return <>{elsewhere}</>

  return (
    <Providers {...props} can={can} whyNot={whyNot}>
      <ShellNavContext.Provider value={nav}>
        {(props.embedded ?? detectIframeEmbed())
          ? <Embedded routes={routes} />
          : <Framed {...props} routes={routes} tabRoutes={tabRoutes} nav={nav} home={first} />}
      </ShellNavContext.Provider>
    </Providers>
  )
}

/** What every page expects around it, embedded or not. */
function Providers({ appName, views, can, whyNot, children }: AppShellProps & { can: Can; whyNot: WhyNot; children: ReactNode }) {
  const navigate = useNavigate()
  const inner = <OpenRecordProvider navigate={navigate}>{children}</OpenRecordProvider>
  return (
    <PermissionProvider can={can} whyNot={whyNot}>
      <TourManager appName={appName}>
        {views ? <ViewsProvider client={views}>{inner}</ViewsProvider> : inner}
      </TourManager>
    </PermissionProvider>
  )
}

// Embedded (iframe): a single page, no chrome or tabs: the host owns navigation.
function Embedded({ routes }: { routes: RouteDef[] }) {
  return (
    <ShellRoutesContext.Provider value={routes}>
      <div className="h-full overflow-y-auto bg-neutral-50">
        <div className="mx-auto max-w-[1440px] p-4 md:p-6">
          <Routes>{routes.map((r) => <Route key={r.path} path={r.path} element={r.element} />)}</Routes>
        </div>
      </div>
    </ShellRoutesContext.Provider>
  )
}

/** Inside the tab store: a tab that becomes active retries what failed in it. */
function RecoverFailedQueries() {
  useRecoverFailedQueries(useTabStore((s) => s.activeKey))
  return null
}

/** An address into a list-with-record tab that is open but not active (a link to /contacts/7 while that tab shows
 *  /contacts/5): the tab takes the new address before it is focused, so the link's record opens, not the old one (the
 *  shell focuses an open static tab as it was). Runs before TabRouterSync (UX round 4 M2). */
function RecordPathSync({ routes, pages }: { routes: RouteDef[]; pages: ShellPage[] }) {
  const api = useTabStoreApi()
  const { pathname, search } = useLocation()
  useEffect(() => {
    const meta = deriveTabMeta(routes, pathname, search)
    if (!meta || !pages.some((p) => p.record && routePath(p) === meta.key)) return
    const open = api.getState().tabs.find((t) => t.key === meta.key)
    if (open && open.path !== meta.path && api.getState().activeKey !== meta.key) api.getState().setTabPath(meta.key, meta.path!)
  }, [pathname, search, routes, pages, api])
  return null
}

function NotFoundHere({ home }: { home: NavEntry }) {
  const navigate = useNavigate()
  return <NotFoundPage action={<Button variant="secondary" size="sm" onClick={() => navigate(home.href)}>Go to {home.label}</Button>} />
}

function Framed({ appName, brand, backLink, user, userActions, headerSlot, wrap, routes, tabRoutes, nav, home, pages }: AppShellProps & {
  routes: RouteDef[]; tabRoutes: RouteDef[]; nav: NavEntry[]; home: NavEntry
}) {
  // An address the app does not have: the shell opens a "Not found" tab for it (TabRouterSync); what that tab says is
  // ours, a route after the app's own (the shell's own catch-all comes after it, so it never shows), not a silent Home.
  const shown = useMemo(() => [...tabRoutes, { path: '*', element: <NotFoundHere home={home} /> }], [tabRoutes, home])
  const [mobileOpen, setMobileOpen] = useState(false)
  const [collapsed, setCollapsed] = useState(false)
  const body = (
    <div className="relative flex h-full overflow-hidden bg-neutral-50">
      {mobileOpen && <div className="fixed inset-0 z-20 bg-black/50 md:hidden" onClick={() => setMobileOpen(false)} aria-hidden="true" />}
      <Sidebar appName={appName} brand={brand} backLink={backLink} nav={nav} mobileOpen={mobileOpen} onClose={() => setMobileOpen(false)}
        collapsed={collapsed} onToggleCollapse={() => setCollapsed((v) => !v)} />
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <Header user={user} actions={userActions} slot={headerSlot} onMobileMenuToggle={() => setMobileOpen((v) => !v)} />
        <RecordPathSync routes={routes} pages={pages} />
        <TabRouterSync routes={routes} />
        <RecoverFailedQueries />
        <div data-shell-tabbar className="contents"><AppTabBar routes={routes} /></div>
        <main className="relative flex-1 overflow-hidden">
          <TabHost routes={shown} pageClassName="mx-auto max-w-[1440px] p-6" />
        </main>
      </div>
    </div>
  )
  return (
    <TabStoreProvider options={{ cap: SHELL_TAB_CAP, initialTabs: [{
      key: home.href, title: home.label, kind: 'page', path: home.href, icon: home.icon, pinned: true, closable: false,
    }], userId: user?.id }}>
      <ShellRoutesContext.Provider value={routes}>{wrap ? wrap(body, routes) : body}</ShellRoutesContext.Provider>
    </TabStoreProvider>
  )
}

// ── Sidebar ───────────────────────────────────────────────────────────────────

function Sidebar({ appName, brand, backLink, nav, mobileOpen, onClose, collapsed, onToggleCollapse }: {
  appName: string; brand?: AppShellProps['brand']; backLink?: AppShellProps['backLink']; nav: NavEntry[]
  mobileOpen: boolean; onClose: () => void; collapsed: boolean; onToggleCollapse: () => void
}) {
  const location = useLocation()
  const brandName = brand?.name || 'UniOps'
  const brandLogo = brand?.logoUrl || null
  const brandInitials = brandName.split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase() || 'UO'
  const logo = (cls: string) => brandLogo
    ? <img src={brandLogo} alt={brandName} className={cn('h-8 w-8 rounded-md bg-white object-contain p-0.5', cls)} />
    : <div className={cn('flex h-8 w-8 items-center justify-center rounded-md bg-white/15', cls)}><span className="text-xs font-bold text-white">{brandInitials}</span></div>
  const navLinkCls = (isActive: boolean) => cn(
    'flex min-h-[44px] items-center gap-2.5 rounded-md px-2 py-2.5 text-sm transition-colors',
    isActive ? 'bg-white/15 font-medium text-white' : 'text-white/70 hover:bg-white/10 hover:text-white/95',
    collapsed && 'justify-center px-0',
  )

  return (
    <aside className={cn(
      'flex h-full shrink-0 flex-col bg-primary-700 transition-all duration-200',
      collapsed ? 'w-16' : 'w-60',
      'max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-30 max-md:w-60 max-md:shadow-2xl',
      mobileOpen ? 'max-md:translate-x-0 max-md:opacity-100' : 'max-md:-translate-x-full max-md:opacity-0',
    )}>
      <div className="flex h-[60px] items-center justify-between gap-2 border-b border-white/10 px-3">
        {collapsed ? logo('mx-auto') : (
          <div className="flex min-w-0 items-center gap-2.5">
            {logo('shrink-0')}
            <div className="min-w-0">
              <p className="truncate text-sm font-bold leading-tight text-white/95">{brandName}</p>
              <p className="truncate text-[10px] leading-tight text-white/70">{appName}</p>
            </div>
          </div>
        )}
        {/* Desktop collapse toggle: hidden on mobile */}
        <button type="button" onClick={onToggleCollapse}
          className="hidden shrink-0 rounded p-1 text-white/50 transition-colors hover:bg-white/10 hover:text-white/90 md:flex"
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
          {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
        </button>
      </div>

      <nav aria-label={`${appName} menu`} className="flex-1 overflow-y-auto px-2 py-4">
        {nav.map(({ label, href, icon, section, disabledReason, count, countLabel }, i) => {
          const Icon = tabIcon(icon)
          return (
            <div key={href}>
              {!collapsed && section && section !== nav[i - 1]?.section && (
                <p className={cn('mb-1 px-2 text-[10px] font-semibold uppercase tracking-wider text-white/70', i > 0 && 'mt-4')}>{section}</p>
              )}
              {disabledReason ? (
                // Held elsewhere (a network zone): listed with a lock, not followed; hover, focus or a tap says why.
                <DisabledReason reason={disabledReason}>
                  <button type="button" title={collapsed ? label : undefined}
                    className={cn(navLinkCls(false), 'w-full cursor-not-allowed opacity-50 hover:bg-transparent')}>
                    {Icon && <Icon aria-hidden className="h-4 w-4 shrink-0" />}
                    {collapsed ? <span className="sr-only">{label}</span> : <span className="truncate">{label}</span>}
                    {!collapsed && <Lock aria-hidden className="ml-auto h-3.5 w-3.5 shrink-0" />}
                  </button>
                </DisabledReason>
              ) : <NavLink to={href} onClick={onClose} title={collapsed ? (count ? `${label}: ${count} ${countLabel ?? ''}`.trim() : label) : undefined}
                className={({ isActive }) => cn(navLinkCls(isActive || location.pathname.startsWith(href + '/')), 'relative')}>
                {Icon && <Icon aria-hidden className="h-4 w-4 shrink-0" />}
                {collapsed ? <span className="sr-only">{label}</span> : <span className="truncate">{label}</span>}
                {!!count && <NavCount n={count} what={countLabel} collapsed={collapsed} />}
              </NavLink>}
            </div>
          )
        })}
      </nav>

      {!collapsed && backLink && (
        <div className="border-t border-white/10 p-3">
          <a href={backLink.href} className="flex items-center gap-2 rounded-md px-2 py-2 text-sm text-white/75 transition-colors hover:bg-white/10 hover:text-white/90">
            <ArrowLeft className="h-4 w-4" /><span>{backLink.label}</span>
          </a>
        </div>
      )}
    </aside>
  )
}

/** A menu entry's number (the shell's own Count, on this menu's colours): the figure, or a dot when collapsed. */
function NavCount({ n, what, collapsed }: { n: number; what?: string; collapsed: boolean }) {
  const text = n > 99 ? '99+' : String(n)
  const said = `${text}${what ? ` ${what}` : ''}`
  return collapsed
    ? <span className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-danger-400"><span className="sr-only">{said}</span></span>
    : <span className="ml-auto rounded-full bg-white/20 px-1.5 font-mono text-xs tabular-nums text-white" title={said}>
        <span aria-hidden>{text}</span><span className="sr-only">{said}</span>
      </span>
}

// ── Header ────────────────────────────────────────────────────────────────────

function Header({ user, actions, slot, onMobileMenuToggle }: {
  user?: ShellUser; actions?: ShellUserAction[]; slot?: ReactNode; onMobileMenuToggle: () => void
}) {
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)
  const panelId = useId()
  const fullName = user?.name ?? 'User'
  // On a phone the header's own controls (the slot: a demo's pickers, say) fold into the person's menu: the bar keeps
  // only the menu button and the person. Rendered in one place at a time, so each control is there once.
  const phone = useMediaQuery(`(max-width: ${BREAKPOINTS.sm - 0.02}px)`)
  const fold = phone && !!user && !!slot
  const initials = fullName.split(' ').map((w) => w[0]).join('').slice(0, 2).toUpperCase() || 'U'

  // Close the menu on an outside click or Esc.
  useEffect(() => {
    if (!menuOpen) return
    // A pick in a list the menu opened (a Select in the folded slot: portalled out of the menu) is not outside it.
    const click = (e: MouseEvent) => {
      const t = e.target as Element
      if (menuRef.current && !menuRef.current.contains(t) && !t.closest?.('[data-radix-popper-content-wrapper]')) setMenuOpen(false)
    }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenuOpen(false) }
    document.addEventListener('mousedown', click)
    document.addEventListener('keydown', key)
    return () => { document.removeEventListener('mousedown', click); document.removeEventListener('keydown', key) }
  }, [menuOpen])

  return (
    <header className="flex h-[60px] shrink-0 items-center gap-4 border-b border-neutral-200 bg-white px-4 md:px-6">
      <button type="button" className="rounded-md p-2 text-neutral-500 hover:bg-neutral-50 md:hidden" aria-label="Open menu" onClick={onMobileMenuToggle}>
        <Menu className="h-5 w-5" />
      </button>
      <div className="flex-1" />
      {!fold && slot}
      {user && (
        <div className="relative" ref={menuRef}>
          {/* A disclosure (button + the list it shows), not an ARIA menu: a menu role promises arrow-key handling. */}
          {/* Named even where only the initials show (a narrow window): a screen reader says whose menu it is. */}
          <button type="button" onClick={() => setMenuOpen((v) => !v)} aria-expanded={menuOpen} aria-controls={panelId}
            aria-label={fullName} title={fullName}
            className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-neutral-700 transition-colors hover:bg-neutral-50">
            <div aria-hidden className="flex h-7 w-7 items-center justify-center rounded-full bg-primary-700/10 text-xs font-semibold text-primary-700 ring-2 ring-primary-700/30">
              {initials}
            </div>
            <span className="hidden font-medium sm:block">{fullName}</span>
            <ChevronDown aria-hidden className={cn('h-3.5 w-3.5 text-neutral-500 transition-transform', menuOpen && 'rotate-180')} />
          </button>
          {menuOpen && (
            <div id={panelId} role="group" aria-label={fullName}
              className={cn('absolute right-0 top-full z-50 mt-1 rounded-lg border border-neutral-200 bg-white py-1 shadow-lg',
                fold ? 'w-[min(20rem,calc(100vw-2rem))]' : 'w-52')}>
              <div className="border-b border-neutral-100 px-3 py-2.5">
                <p className="text-sm font-semibold text-neutral-900">{fullName}</p>
                {user.detail && <div className="break-words text-xs text-neutral-500">{user.detail}</div>}
              </div>
              {fold && <div data-header-slot className="border-b border-neutral-100 px-3 py-2.5">{slot}</div>}
              {(actions ?? []).map((a) => {
                const cls = cn('flex w-full items-center gap-2 px-3 py-2 text-sm transition-colors',
                  a.danger ? 'mt-1 border-t border-neutral-100 text-danger-600 hover:bg-danger-50' : 'text-neutral-700 hover:bg-neutral-50')
                const select = () => { setMenuOpen(false); a.onSelect() }
                return a.href
                  ? <a key={a.label} href={a.href} onClick={select} className={cls}>{a.label}</a>
                  : <button key={a.label} type="button" onClick={select} className={cls}>
                    {a.danger && <LogOut aria-hidden className="h-4 w-4" />}{a.label}
                  </button>
              })}
            </div>
          )}
        </div>
      )}
    </header>
  )
}
