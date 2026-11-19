import { useEffect, useState } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import {
  Button, Sidebar as ShellSidebar, TabBar, TabHost, TabRouterSync, TabStoreProvider, Topbar, UserMenu, useSidebarCollapsed,
} from '@uniops/shell'
import type { TabMeta } from '@uniops/shell'
import { AlarmClock, CalendarClock, CalendarRange, Eye, FileText, KeyRound, ListTodo, User, Users } from 'lucide-react'
import { hrRoutes } from '@/app/routes'
import { PORTAL_URL } from '@/lib/api'
import { signOut } from '@/lib/signOut'
import { useBranding } from '@/hooks/useBranding'
import { useMe } from '@/lib/performance'

function getStoredSession(): { token: string | null; user: { id?: string; full_name?: string; role?: string } | null } {
  try {
    for (const key of ['hr-auth', 'portal-auth']) {
      const raw = localStorage.getItem(key)
      const state = raw ? JSON.parse(raw)?.state : null
      if (state?.token) return { token: state.token, user: state.user ?? null }
    }
    return { token: null, user: null }
  } catch { return { token: null, user: null } }
}

// Everyone signed in uses Performance (their own reviews, the ones they write).
// HR pages need hr.performance.admin, which hr-api reports in /performance/me
// — and which holding system_admin does not give (PR-ROL-04).
const EVERYONE = [
  { label: 'To do', href: '/performance/todo', icon: ListTodo },
  { label: 'My reviews', href: '/performance/mine', icon: User },
  { label: 'My team', href: '/performance/team', icon: Users },
]
const HR_ONLY = [
  { label: 'Cycles', href: '/performance/cycles', icon: CalendarRange },
  { label: 'Probation', href: '/performance/probation', icon: CalendarClock },
  { label: 'Overdue', href: '/performance/overdue', icon: AlarmClock },
  { label: 'Viewer access', href: '/performance/access', icon: KeyRound },
  { label: 'Forms', href: '/performance/forms', icon: FileText },
]
const SHARED = [{ label: 'Shared with me', href: '/performance/shared', icon: Eye }]
const HR_PATHS = HR_ONLY.map((x) => x.href)

function Sidebar({ mobileOpen, onClose, isHr, hasGrants }: { mobileOpen: boolean; onClose: () => void; isHr: boolean; hasGrants: boolean }) {
  const [collapsed, toggleCollapsed] = useSidebarCollapsed('hr.sidebar.collapsed')
  const { data: branding } = useBranding()
  const items = (list: typeof EVERYONE) => list.map(({ label, href, icon: Icon }) => ({ label, href, icon: <Icon className="h-4 w-4" /> }))
  return (
    <ShellSidebar
      brand={{ name: branding?.name || 'UniOps', tagline: branding?.tagline || 'HR', logoUrl: branding?.logo_data_url || null }}
      sections={[
        { title: 'Performance', items: items(hasGrants ? [...EVERYONE, ...SHARED] : EVERYONE) },
        ...(isHr ? [{ title: 'Performance — HR', items: items(HR_ONLY) }] : []),
      ]}
      collapsed={collapsed}
      onToggleCollapse={toggleCollapsed}
      mobileOpen={mobileOpen}
      onMobileClose={onClose}
      portalUrl={PORTAL_URL}
    />
  )
}

function Header({ onMobileMenuToggle }: { onMobileMenuToggle: () => void }) {
  const { user } = getStoredSession()
  const roleLabel = (user?.role ?? '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
  return (
    <Topbar onMobileMenu={onMobileMenuToggle} className="relative z-10"
      end={<UserMenu name={user?.full_name ?? 'User'} subtitle={roleLabel}
        items={[{ label: 'Portal Home', icon: <User />, href: `${PORTAL_URL}/` }]} onSignOut={signOut} />} />
  )
}

const INITIAL_TABS: TabMeta[] = [
  { key: '/performance/todo', title: 'To do', kind: 'page', path: '/performance/todo', icon: 'ListTodo', pinned: true, closable: false },
]

function detectIframeEmbed(): boolean {
  try { return typeof window !== 'undefined' && window.self !== window.top } catch { return true }
}
const IS_EMBEDDED = detectIframeEmbed()

export default function AppLayout() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const { token, user } = getStoredSession()
  const me = useMe()
  const { pathname } = useLocation()

  useEffect(() => {
    if (!token) {
      window.location.href = `${PORTAL_URL}?returnUrl=${encodeURIComponent(window.location.href)}`
    }
  }, [token])

  if (!token) {
    return <div className="flex h-screen items-center justify-center text-sm text-fg-muted">Redirecting to portal for authentication…</div>
  }
  if (me.isLoading) {
    return <div className="flex h-screen items-center justify-center text-sm text-fg-muted">Loading…</div>
  }
  if (me.isError && !me.data) {
    const unreachable = me.error instanceof TypeError
    return (
      <div className="flex h-screen flex-col items-center justify-center gap-3 px-4 text-center text-sm text-fg-muted">
        <p className="font-medium text-fg-secondary">Couldn't open HR.</p>
        <p className="max-w-md">{unreachable
          ? "Your browser couldn't reach the UniOps server. Check your network or VPN connection; if Chrome asked about local network access for this site, allow it in Site settings."
          : `The server returned an error: ${me.error?.message ?? 'unknown error'}`}</p>
        <div className="flex items-center gap-4">
          <Button variant="link" onClick={() => me.refetch()} disabled={me.isFetching}>{me.isFetching ? 'Retrying…' : 'Try again'}</Button>
          <a href={PORTAL_URL} className="font-medium text-primary-600 hover:underline">Back to UniOps Portal</a>
        </div>
      </div>
    )
  }
  const isHr = !!me.data?.is_hr
  // An HR page opened without HR access lands on To do (hr-api refuses it anyway).
  if (!isHr && HR_PATHS.some((p) => pathname.startsWith(p))) return <Navigate to="/performance/todo" replace />

  if (IS_EMBEDDED) {
    return (
      <div className="h-screen overflow-y-auto bg-canvas">
        <div className="mx-auto max-w-[1440px] p-4 md:p-6">
          <Routes>{hrRoutes.map((r) => <Route key={r.path} path={r.path} element={r.element} />)}</Routes>
        </div>
      </div>
    )
  }

  return (
    <TabStoreProvider options={{ initialTabs: INITIAL_TABS, userId: user?.id }}>
      <div className="relative flex h-screen overflow-hidden bg-canvas">
        <Sidebar mobileOpen={mobileOpen} onClose={() => setMobileOpen(false)} isHr={isHr} hasGrants={!!me.data?.has_grants} />
        <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
          <Header onMobileMenuToggle={() => setMobileOpen((v) => !v)} />
          <TabRouterSync routes={hrRoutes} />
          <TabBar />
          <main className="relative flex-1 overflow-hidden">
            <TabHost routes={hrRoutes} pageClassName="mx-auto max-w-[1440px] p-6" />
          </main>
        </div>
      </div>
    </TabStoreProvider>
  )
}
