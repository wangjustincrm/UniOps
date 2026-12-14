import {
  ApiProblem, Button, Link, MessagesProvider, Notice, PlatformProvider, RouterProvider, send, useCompatSkewed,
  ListPage, useCan, useSession, useSessionStore, useT,
} from '@platform/web'
import type { ReactNode } from 'react'
import { Navigate, Route, Routes, useHref, useLocation, useNavigate, useSearchParams } from 'react-router'

import { categoryForm, categoryPath } from './catalog'
import { categoryPage, requestForm } from './composition'
import { COMPAT } from './gen/compat.gen'
import { platformAppConfigGet } from './gen/platform.gen'
import { requestsRequest } from './gen/requests.request.gen'
import type { AppConfigOut } from './gen/types.gen'
import { MESSAGES } from './messages'
import { CategoryComparePage } from './pages/CategoryComparePage'
import { CategoryPage } from './pages/CategoryPage'
import { CustomerPage, CustomerView } from './pages/CustomerPage'
import { RequestPage } from './pages/RequestPage'
import { requestPagePlacement, requestPath } from './requests'
import { customerPagePlacement } from './sales'
import { salesCustomer } from './gen/sales.customer.gen'

const LOGOUT = { operationId: 'auth__logout', method: 'POST', path: '/auth/logout', routeClass: 'public' }

function SignInFailed() {
  const t = useT()
  const [params] = useSearchParams()
  return (
    <main className="page">
      <h1>{t('app.failed')}</h1>
      <p>{t('platform.reference')}: <span className="mono">{params.get('cid') ?? ''}</span></p>
      <p><a className="link" href="/auth/login?return_to=/">{t('app.sign_in')}</a></p>
    </main>
  )
}

function Gate({ children }: { children: ReactNode }) {
  const t = useT()
  const session = useSession<AppConfigOut>()
  const location = useLocation()
  if (session.status === 'loading') return <main className="page"><p>{t('app.loading')}</p></main>
  if (session.status === 'error') return <main className="page"><Notice tone="error">{t('app.unavailable')}</Notice></main>
  if (session.status === 'signed_out') {
    const returnTo = encodeURIComponent(location.pathname + location.search)
    return (
      <main className="page">
        <h1>{t('app.title')}</h1>
        <p>{t('app.signed_out')}</p>
        <p><a className="link" id="sign-in" href={`/auth/login?return_to=${returnTo}`}>{t('app.sign_in')}</a></p>
      </main>
    )
  }
  return <>{children}</>
}

function Shell({ children }: { children: ReactNode }) {
  const t = useT()
  const store = useSessionStore()
  const session = useSession<AppConfigOut>()
  const skewed = useCompatSkewed()
  const readsRequests = useCan(requestsRequest.permissions.read)
  const readsCustomers = useCan(salesCustomer.permissions.read)
  const signOut = async () => {
    try { await send(LOGOUT, {}) } catch (e) { if (!(e instanceof ApiProblem)) throw e }
    await store.signedOut()
  }
  return (
    <>
      <header className="app-header">
        <Link href="/catalog/categories">{t('app.title')}</Link>
        <nav aria-label="Main"><Link href="/catalog/categories">{t('catalog.category.label_plural')}</Link>{' '}
          <Link href="/catalog/compare">{t('catalog.category.compare')}</Link>
          {readsRequests ? <>{' '}<Link href="/requests">{t(requestsRequest.labelPlural)}</Link></> : null}
          {readsCustomers ? <>{' '}<Link href="/sales/customers">{t(salesCustomer.labelPlural)}</Link></> : null}</nav>
        {session.status === 'ready' ? (
          <span className="who">
            <span data-actor-tag={session.actorTag}>{session.config.actor.displayName}</span>
            <Button variant="secondary" onPress={() => void signOut()}>{t('app.sign_out')}</Button>
          </span>
        ) : null}
      </header>
      {skewed ? (
        <Notice tone="info">{t('app.skewed')} <Button variant="secondary" onPress={() => window.location.reload()}>{t('app.reload')}</Button></Notice>
      ) : null}
      <main className="page">{children}</main>
    </>
  )
}

export function App() {
  const navigate = useNavigate()
  return (
    <MessagesProvider messages={MESSAGES}>
      <RouterProvider navigate={(to, options) => void navigate(to, options)} useHref={useHref}>
        <Routes>
          <Route path="/auth/failed" element={<SignInFailed />} />
          <Route path="*" element={
            <PlatformProvider loadConfig={platformAppConfigGet} compat={COMPAT}>
              <Gate>
                <Shell>
                  <Routes>
                    <Route path="/" element={<Navigate to="/catalog/categories" replace />} />
                    <Route path="/catalog/categories" element={
                      <ListPage placement={categoryPage} form={categoryForm} newLabel="catalog.category.new"
                        onCreated={(r) => void navigate(categoryPath(r.id), { state: { saved: true } })} />} />
                    <Route path="/catalog/compare" element={<CategoryComparePage />} />
                    <Route path="/catalog/categories/:id" element={<CategoryPage />} />
                    <Route path="/requests" element={
                      <ListPage placement={requestPagePlacement} form={requestForm} newLabel="requests.request.new"
                        onCreated={(r) => void navigate(requestPath(r.id))} />} />
                    <Route path="/requests/:id" element={<RequestPage form={requestForm} />} />
                    <Route path="/sales/customers" element={<ListPage placement={customerPagePlacement} record={(id) => <CustomerView id={id} />} />} />
                    <Route path="/sales/customers/:id" element={<CustomerPage />} />
                    <Route path="*" element={<p>{MESSAGES['app.not_found']}</p>} />
                  </Routes>
                </Shell>
              </Gate>
            </PlatformProvider>
          } />
        </Routes>
      </RouterProvider>
    </MessagesProvider>
  )
}
