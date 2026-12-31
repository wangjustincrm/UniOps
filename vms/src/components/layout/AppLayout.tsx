import { useState, useEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { CalendarCheck, ListChecks, UserCheck, Plus, ScanLine, User, LayoutDashboard, FileSearch, FileDown, Settings, Inbox, ClipboardCheck, Mail, Send } from 'lucide-react'
import { useFeatures, useMyVmsTasks } from '@/services/api'
import { signOut } from '@/lib/signOut'
import { useBranding } from '@/hooks/useBranding'
import { TabStoreProvider, TabHost, TabRouterSync, TabStrip, withTabRefresh, Sidebar as ShellSidebar, Topbar, UserMenu, roleLabel, useSidebarCollapsed } from '@uniops/shell'
import type { TabMeta } from '@uniops/shell'
import { vmsRoutes } from '@/app/routes'

// List, detail and report tabs re-read their data when the user comes back to
// them and get a Refresh button beside the tab bar, as in every module
// (TabQueryScope in @uniops/shell, ISS-0299; EPMS.md UI-TAB-004). Create / edit
// forms, imports and settings pages are left out on purpose: a refetch there
// could re-seed a form from the server and wipe what was typed.
const REFRESHABLE_ROUTES = [
  '/dashboard', '/tasks', '/', '/all', '/active', '/audit-log', '/reports', '/health-declarations',
  '/invitations', '/invitations/:invitationId', '/check-in/:token',
  '/visitor/:visitorId/compliance', '/:visitId',
]
const tabRoutes = withTabRefresh(vmsRoutes, REFRESHABLE_ROUTES)

const PORTAL_URL = (import.meta.env.VITE_PORTAL_URL as string | undefined) || 'http://localhost:5174'

// ── Auth helpers ──────────────────────────────────────────────────────────────

function getStoredSession(): { token: string | null; user: { id?: string; full_name?: string; role?: string } | null } {
  try {
    for (const key of ['vms-auth', 'portal-auth']) {
      const raw = localStorage.getItem(key)
      const state = raw ? JSON.parse(raw)?.state : null
      if (state?.token) return { token: state.token, user: state.user ?? null }
    }
    return { token: null, user: null }
  } catch { return { token: null, user: null } }
}

// ── Navigation ────────────────────────────────────────────────────────────────

const NAV = [
  { label: 'Dashboard',      href: '/dashboard', icon: LayoutDashboard },
  { label: 'Task Inbox',     href: '/tasks',     icon: Inbox           },
  { label: 'Today’s Visits', href: '/',          icon: CalendarCheck   },
  { label: 'All Visits',     href: '/all',       icon: ListChecks      },
  { label: 'On-Site Now',    href: '/active',    icon: UserCheck       },
  { label: 'New Visit',      href: '/new',       icon: Plus            },
  { label: 'Invite Visitors', href: '/invitations/new', icon: Send     },
  { label: 'Invitations',    href: '/invitations', icon: Mail          },
  { label: 'Check Out',      href: '/check-out', icon: ScanLine        },
]

// Shown only when the invitations release switch is open for the user.
const INVITATION_HREFS = new Set(['/invitations/new', '/invitations'])

const AUDIT_NAV = [
  { label: 'Audit Log',           href: '/audit-log',           icon: FileSearch     },
  { label: 'Reports',             href: '/reports',             icon: FileDown       },
  { label: 'Health Declarations', href: '/health-declarations', icon: ClipboardCheck },
]

const ADMIN_NAV = [
  { label: 'VMS Admin',      href: '/admin',     icon: Settings        },
]

const AUDIT_ROLES = new Set(['auditor', 'system_admin'])
const ADMIN_ROLES = new Set(['system_admin'])

// ── Sidebar ───────────────────────────────────────────────────────────────────

// Frame, colours and behaviour come from the Shell; VMS supplies nav + branding.
function Sidebar({ mobileOpen, onClose }: { mobileOpen: boolean; onClose: () => void }) {
  const [collapsed, toggleCollapsed] = useSidebarCollapsed('vms.sidebar.collapsed')
  const location = useLocation()
  const { user } = getStoredSession()
  const canAudit = !!user?.role && AUDIT_ROLES.has(user.role)
  const canAdmin = !!user?.role && ADMIN_ROLES.has(user.role)
  const { data: tasks } = useMyVmsTasks()
  const taskCount = tasks?.length ?? 0
  const { data: branding } = useBranding()
  // The invitations release switch (VMS Admin → Invitations): hidden until the
  // server says the feature is open for this user.
  const { data: features } = useFeatures()
  const visitNav = NAV.filter((n) => !INVITATION_HREFS.has(n.href) || !!features?.invitations)

  // "/" matches Today's Visits exactly (not as a prefix of every route). A
  // longer entry wins over its prefix: /invitations/new is Invite Visitors,
  // not Invitations as well.
  const matchesNav = (href: string) =>
    href === '/' ? location.pathname === '/'
      : location.pathname.startsWith(href)
        && !NAV.some((n) => n.href.length > href.length && n.href.startsWith(href) && location.pathname.startsWith(n.href))
  const item = ({ label, href, icon: Icon }: { label: string; href: string; icon: typeof Plus }) => ({
    label, href, icon: <Icon className="h-4 w-4" />, active: matchesNav(href),
    badge: href === '/tasks' && taskCount > 0 ? taskCount : undefined,
  })

  return (
    <ShellSidebar
      brand={{
        name: branding?.name || 'UniOps',
        tagline: branding?.tagline || 'Visitor Management',
        logoUrl: branding?.logo_data_url || null,
      }}
      sections={[
        { title: 'Visits', items: visitNav.map(item) },
        ...(canAudit ? [{ title: 'Compliance', items: AUDIT_NAV.map(item) }] : []),
        ...(canAdmin ? [{ title: 'Admin', items: ADMIN_NAV.map(item) }] : []),
      ]}
      collapsed={collapsed}
      onToggleCollapse={toggleCollapsed}
      mobileOpen={mobileOpen}
      onMobileClose={onClose}
      portalUrl={PORTAL_URL}
    />
  )
}

// ── Header ────────────────────────────────────────────────────────────────────

function Header({ onMobileMenuToggle }: { onMobileMenuToggle: () => void }) {
  const { user } = getStoredSession()
  return (
    <Topbar
      onMobileMenu={onMobileMenuToggle}
      className="relative z-10"
      end={
        <UserMenu
          name={user?.full_name ?? 'User'}
          subtitle={roleLabel(user?.role)}
          items={[{ label: 'Portal Home', icon: <User />, href: `${PORTAL_URL}/` }]}
          onSignOut={signOut}
        />
      }
    />
  )
}

// ── AppLayout ─────────────────────────────────────────────────────────────────

const VMS_INITIAL_TABS: TabMeta[] = [
  { key: '/dashboard', title: 'Dashboard', kind: 'page', path: '/dashboard', icon: 'LayoutDashboard', pinned: true, closable: false },
]

export default function AppLayout() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const { token, user } = getStoredSession()

  useEffect(() => {
    if (!token) {
      const returnUrl = encodeURIComponent(window.location.href)
      window.location.href = `${PORTAL_URL}?returnUrl=${returnUrl}`
    }
  }, [token])

  if (!token) {
    return (
      <div className="flex h-screen items-center justify-center text-sm text-fg-muted">
        Redirecting to portal for authentication…
      </div>
    )
  }

  return (
    <TabStoreProvider options={{ initialTabs: VMS_INITIAL_TABS, userId: user?.id }}>
      {/* print: — only the page content goes to paper (badges): white background,
          no tab bar, and no fixed-height clipping so multi-page prints are not cut. */}
      <div className="relative flex h-screen overflow-hidden bg-canvas print:h-auto print:overflow-visible print:bg-surface">
        {/* The Shell Sidebar draws its own mobile backdrop and hides in print. */}
        <Sidebar mobileOpen={mobileOpen} onClose={() => setMobileOpen(false)} />

        <div className="flex flex-1 flex-col overflow-hidden min-w-0">
          <Header onMobileMenuToggle={() => setMobileOpen(v => !v)} />
          <TabRouterSync routes={vmsRoutes} />
          <div className="shrink-0 print:hidden">
            <TabStrip />
          </div>
          <main className="relative flex-1 overflow-hidden">
            <TabHost routes={tabRoutes} pageClassName="mx-auto max-w-[1440px] p-6" />
          </main>
        </div>
      </div>
    </TabStoreProvider>
  )
}
