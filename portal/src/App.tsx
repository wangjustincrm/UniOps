import { useEffect } from 'react'
import { BrowserRouter, Routes, Route, Navigate, Link, useLocation } from 'react-router-dom'
import { NoRouteMatched, SelectLookProvider } from '@uniops/shell'
import { PortalPageLayout } from '@/components/layout/PortalPageLayout'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useAuthStore } from '@/store/auth'
import { AssistantMount } from '@/components/AssistantMount'
import { encodeSession, safeReturnUrl, goToReturnUrl } from '@/lib/api'
import { loginPathFor, requestedReturnPath } from '@/lib/returnPath'
import PortalHome from '@/pages/PortalHome'
import LoginPage from '@/pages/LoginPage'
import AdminPanel from '@/pages/admin/AdminPanel'
import LogoutPage from '@/pages/LogoutPage'
import DataMaintenance from '@/pages/admin/DataMaintenance'
import ForcePasswordChangePage from '@/pages/ForcePasswordChangePage'
import AccessControl from '@/pages/admin/AccessControl'
import ApprovalRouting from '@/pages/admin/ApprovalRouting'
import ApprovalDelegation from '@/pages/admin/ApprovalDelegation'
import MdmUsers from '@/pages/mdm/MdmUsers'
import MdmDepartments from '@/pages/mdm/MdmDepartments'
import StaffList from '@/pages/mdm/staff/StaffList'
import StaffDetail from '@/pages/mdm/staff/StaffDetail'
import StaffImport from '@/pages/mdm/staff/StaffImport'
import StaffDepartmentMap from '@/pages/mdm/staff/StaffDepartmentMap'
import StaffNcTodo from '@/pages/mdm/staff/StaffNcTodo'
import OrgChart from '@/pages/mdm/org/OrgChart'

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } },
})

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, user } = useAuthStore()
  const { pathname, search } = useLocation()
  // Carry the query string across (a sub-app's ?returnUrl=… arrives on "/"):
  // a bare Navigate would drop it and the user would lose the page they asked
  // for after signing in. Any other Portal page (e.g. /admin?section=security
  // from an EPMS Admin card) goes along as ?next=, so the sign-in returns to
  // it instead of Home (ISS-0306, 30/11).
  if (!isAuthenticated) {
    return pathname === '/'
      ? <Navigate to={{ pathname: '/login', search }} replace />
      : <Navigate to={loginPathFor(pathname + search)} replace />
  }
  // Password rotation gate — swallows every authenticated route (including the
  // module launcher, so no SSO handoff is minted either) until the account
  // clears must_change_password. /logout stays reachable: it is unguarded.
  if (user?.must_change_password) return <ForcePasswordChangePage />
  return <>{children}</>
}

function PublicRoute({ children }: { children: React.ReactNode }) {
  const { isAuthenticated } = useAuthStore()
  const { search } = useLocation()
  if (isAuthenticated) {
    // Signed in with a requested Portal page (?next=, see lib/returnPath.ts):
    // go there; otherwise Home, keeping any returnUrl (PORTAL.md LP-004).
    const next = requestedReturnPath(search)
    return <Navigate to={next ?? { pathname: '/', search }} replace />
  }
  return <>{children}</>
}

/**
 * Bounce an already-signed-in user straight back to the module that sent them.
 *
 * A sub-app whose own session lapsed redirects to `${PORTAL_URL}?returnUrl=…`.
 * When Portal's session is still good there is no login form to go through, so
 * the launcher would just sit there and the user would have to click the module
 * again. Mint the handoff here instead. Sits inside ProtectedRoute, so the
 * password-rotation gate still wins over it.
 */
function ReturnUrlGate({ children }: { children: React.ReactNode }) {
  const { user, token, refreshToken } = useAuthStore()
  const { search } = useLocation()
  const target = safeReturnUrl(new URLSearchParams(search).get('returnUrl'))
  const leaving = !!(target && user && token)

  useEffect(() => {
    if (target && user && token) {
      goToReturnUrl(target, encodeSession(token, refreshToken ?? '', user))
    }
  }, [target, user, token, refreshToken])

  if (leaving) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-fg-muted">
        Signing you in…
      </div>
    )
  }
  return <>{children}</>
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      {/* ISS-0432 step 1: Portal opens every Select as the themed list. */}
      <SelectLookProvider look="themed">
      <BrowserRouter>
        <Routes>
          {/* Portal is now the launcher + platform admin only. Finance/Budget
              moved to the standalone Finance app (finance/, port 5177). */}
          <Route path="/login" element={<PublicRoute><LoginPage /></PublicRoute>} />
          <Route path="/" element={<ProtectedRoute><ReturnUrlGate><PortalHome /></ReturnUrlGate></ProtectedRoute>} />
          <Route path="/admin" element={<ProtectedRoute><AdminPanel /></ProtectedRoute>} />
          <Route
            path="/admin/data-maintenance"
            element={<ProtectedRoute><DataMaintenance /></ProtectedRoute>}
          />
          <Route
            path="/admin/access-control"
            element={<ProtectedRoute><AccessControl /></ProtectedRoute>}
          />
          <Route
            path="/admin/approval-routing"
            element={<ProtectedRoute><ApprovalRouting /></ProtectedRoute>}
          />
          <Route
            path="/admin/approval-delegation"
            element={<ProtectedRoute><ApprovalDelegation /></ProtectedRoute>}
          />
          {/* Public logout route — clears Portal session, no auth guard */}
          <Route path="/mdm/users" element={<ProtectedRoute><MdmUsers /></ProtectedRoute>} />
          <Route path="/mdm/departments" element={<ProtectedRoute><MdmDepartments /></ProtectedRoute>} />
          <Route path="/mdm/org-chart" element={<ProtectedRoute><OrgChart /></ProtectedRoute>} />
          <Route path="/mdm/staff" element={<ProtectedRoute><StaffList /></ProtectedRoute>} />
          <Route path="/mdm/staff/import" element={<ProtectedRoute><StaffImport /></ProtectedRoute>} />
          <Route path="/mdm/staff/department-mapping" element={<ProtectedRoute><StaffDepartmentMap /></ProtectedRoute>} />
          <Route path="/mdm/staff/nc-todo" element={<ProtectedRoute><StaffNcTodo /></ProtectedRoute>} />
          <Route path="/mdm/staff/:id" element={<ProtectedRoute><StaffDetail /></ProtectedRoute>} />
          <Route path="/logout" element={<LogoutPage />} />
          {/* An unknown URL says so instead of jumping to the home page
              (PORTAL UI-TAB-004, ISS-0420 A23). */}
          <Route path="*" element={(
            <ProtectedRoute>
              <PortalPageLayout activeKey="">
                <NoRouteMatched>
                  <p className="mt-2"><Link to="/" className="text-primary-600 hover:underline">Go to the Portal home page</Link></p>
                </NoRouteMatched>
              </PortalPageLayout>
            </ProtectedRoute>
          )} />
        </Routes>
        {/* Inside the Router: it reads the location. Outside Routes so it
            survives navigation rather than remounting per page. */}
        <AssistantMount />
      </BrowserRouter>
      </SelectLookProvider>
    </QueryClientProvider>
  )
}
