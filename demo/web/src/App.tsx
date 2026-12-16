import { useQuery, MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AppShell, AskHost, AUDIT_HELP, AuditLogPage, Cluster, HelpProvider, PLATFORM_HELP, createAuditLogClient, RecordNavContext, useCan, IMPERSONATION_MINE_KEY, ImpersonationBanner, OrgUnitsPage, RolesPage, Select, Text, ToastProvider, UsersPage, businessErrorOf, refetchOnWindowFocus, whyNotFromMe, type RecordKey, type RecordNav, type ShellAccess, type ShellPage } from '@uniops/base-ui'
import { useEffect, useMemo, useState } from 'react'
import { BrowserRouter, useNavigate } from 'react-router-dom'
import { api, identity, type Me } from './api'
import ContactsPage from './contacts/ContactsPage'
import HomePage from './HomePage'
import { Gallery } from './gallery/Gallery'
import { currentImpersonation, currentNetwork, currentPerson, impersonationTarget, keepImpersonation, NETWORKS, PEOPLE, pickNetwork, pickPerson, SESSION_EVENT, type DemoNetwork, type Login } from './devIdentity'

// A Login-as session the server ended (Back elsewhere, expired, rights changed): forget it; the app reads everything
// again as the real person and the banner goes.
const ended = (e: unknown) => { if (businessErrorOf(e)?.code === 'impersonation.ended') keepImpersonation(null) }

const queryClient: QueryClient = new QueryClient({
  // Window focus refetches only failed queries (base-ui shell/recoverFailedQueries).
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus } },
  queryCache: new QueryCache({ onError: ended }),
  // A write that worked: everything on screen is read again (as in Sales).
  mutationCache: new MutationCache({ onSuccess: () => queryClient.invalidateQueries(), onError: ended }),
})

const auditLog = createAuditLogClient(api)

// The record types with a page here (its record route): a change of one links to it; any other is named only.
const RECORD_PAGES: Record<string, string> = { 'contacts.contact': '/contacts' }
const recordHref = (r: RecordKey) => (RECORD_PAGES[r.type] ? `${RECORD_PAGES[r.type]}/${encodeURIComponent(String(r.key))}` : null)

const AUDIT_HELP_LAYERS = [PLATFORM_HELP, AUDIT_HELP]

/** The audit log with the tabs this person has: Changes (audit.read), Requests (audit.requests.read). A changed
 *  record opens on its own page, and the page has its help (both only here: the rest of the demo is as it was). */
function AuditLogScreen() {
  const navigate = useNavigate()
  const nav = useMemo<RecordNav>(() => ({
    href: recordHref, open: (r) => { const to = recordHref(r); if (to) navigate(to) }, isOpen: () => false, subscribe: () => () => {},
  }), [navigate])
  return (
    <HelpProvider layers={AUDIT_HELP_LAYERS}>
      <RecordNavContext.Provider value={nav}>
        <AuditLogPage client={auditLog} changes={useCan('audit.read')} requests={useCan('audit.requests.read')} />
      </RecordNavContext.Provider>
    </HelpProvider>
  )
}

/** Users, with Login-as: once started, the app acts as the person from their own Home ("/" lands on the first page
 *  they may open: ux §7 M3), not from the administrator's screen they no longer may hold. */
function UsersScreen() {
  const navigate = useNavigate()
  return <UsersPage client={identity} onLoginAs={(s) => { keepImpersonation(s.session_id, s.target_id); navigate('/') }} />
}

/** The demo's pages, declared once: the shell builds the menu, the routes and the tabs from them. */
const PAGES: ShellPage[] = [
  { path: '/home', label: 'Home', icon: 'Home', permission: 'contacts.read', element: <HomePage />, section: 'Demo' },
  // record: the open contact is in the address (/contacts/42): a reload or a link opens it (UX round 4 M2)
  { path: '/contacts', label: 'Contacts', icon: 'Users', permission: 'contacts.read', element: <ContactsPage />, section: 'Records', record: 'id' },
  // The base's identity screens (base-ui identity/), over the demo's own API client: who may sign in, what each role may do.
  // record: /users/7 opens that person (where "End this session" returns, ux §7 M3)
  { path: '/users', label: 'Users', icon: 'UserCog', permission: 'identity.users.read', element: <UsersScreen />, section: 'Administration', record: 'id' },
  { path: '/roles', label: 'Roles', icon: 'ShieldCheck', permission: 'identity.roles.read', element: <RolesPage client={identity} />, section: 'Administration' },
  { path: '/org-units', label: 'Organization units', icon: 'Building2', permission: 'identity.org_units.read', element: <OrgUnitsPage client={identity} />, section: 'Administration' },
  // The audit log (audit-log note slices 1–2): Changes for audit.read (the administrator: what they can read; Ada: all),
  // Requests for the Auditor (audit.requests.read); never exported. The Requests tab is always with audit.read here.
  { path: '/audit-log', label: 'Audit log', icon: 'ScrollText', permission: 'audit.read', element: <AuditLogScreen />, section: 'Administration' },
  // Every base-ui component live (in-memory data only): for those who build the system, so shown to administrators
  // only (UX round 4 L3); the key is the one the Roles screen needs.
  { path: '/gallery', label: 'Components', icon: 'LayoutGrid', permission: 'identity.roles.read', element: <Gallery />, section: 'Base UI' },
]

function PersonPicker({ value, onPick }: { value: Login | null; onPick: (l: Login) => void }) {
  return (
    <Cluster gap={2} size="sm">
      <Text tone="muted">Signed in as (demo)</Text>
      <Select aria-label="Signed in as (demo)" value={value} placeholder="Pick a person" className="w-full sm:w-72"
        onChange={(v) => { if (v) onPick(v as Login) }}
        options={PEOPLE.map((p) => ({ value: p.login, label: `${p.name} (${p.note})` }))} />
    </Cluster>
  )
}

/** DEV ONLY: where the requests come from (P1.1b §10): the identity screens count only from the intranet. */
function NetworkPicker({ value, onPick }: { value: DemoNetwork; onPick: (n: DemoNetwork) => void }) {
  return (
    <Cluster gap={2} size="sm">
      <Text tone="muted">Network (demo)</Text>
      <Select aria-label="Network (demo)" value={value} className="w-full sm:w-72"
        onChange={(v) => { if (v) onPick(v as DemoNetwork) }}
        options={NETWORKS.map((n) => ({ value: n.value, label: n.label }))} />
    </Cluster>
  )
}

function Shell({ person, onPick, network, onNetwork }: {
  person: Login | null; onPick: (l: Login) => void; network: DemoNetwork; onNetwork: (n: DemoNetwork) => void
}) {
  const me = useQuery({ queryKey: ['me', person, network], queryFn: () => api.get<Me>('/me'), enabled: person !== null })
  const picker = <PersonPicker value={person} onPick={onPick} />
  const header = <Cluster gap={4}>{picker}<NetworkPicker value={network} onPick={onNetwork} /></Cluster>
  const seen = me.data?.network
  const where = seen ? `${seen.ip ?? 'unknown address'} · ${seen.zones.length ? seen.zones.join(', ') : 'no network zone'}` : null
  const access: ShellAccess = person === null
    ? { status: 'blocked', title: 'UniOps Base demo: choose who you are to try it.', detail: picker }
    : me.isPending ? { status: 'loading' }
      : me.isError ? { status: 'error', message: me.error.message, unreachable: me.error instanceof TypeError, retry: () => void me.refetch(), retrying: me.isFetching }
        : { status: 'ready', can: (k) => me.data.permissions.includes(k), whyNot: whyNotFromMe(me.data) }
  // A Login-as session of this person's, in this tab or another (ux §7 H5): every tab's banner says so and can end it.
  // Asked again every 30 s and on returning to the tab, so a session ended or expired elsewhere leaves this one too
  // (the tab holding it gets 409 impersonation.ended, and forgets it).
  const navigate = useNavigate()
  const mine = useQuery({ queryKey: IMPERSONATION_MINE_KEY, queryFn: identity.myImpersonation, enabled: person !== null,
    refetchInterval: 30_000, refetchOnWindowFocus: 'always' })
  // "End this / that session": it ends on the server, is forgotten here (also when the server says it already has: a
  // 409 impersonation.ended), and the administrator is back on that person's record in Users (ux §7 M3).
  const end = async () => {
    const target = impersonationTarget() ?? mine.data?.target_id ?? null
    try { await identity.endImpersonation() } finally {
      keepImpersonation(null)
      if (target) navigate(`/users/${target}`)
    }
  }
  return (
    <AppShell appName="Base Demo" appId="demo" pages={PAGES} access={access} headerSlot={header}
      banner={<ImpersonationBanner me={me.data} elsewhere={mine.data} onEnd={end} />}
      user={me.data ? { id: me.data.user_id, name: me.data.name, detail: [where, me.data.permissions.join(', ')].filter(Boolean).join(' — ') } : undefined}
      noAccessHint={<>Pick another person or network: {header}</>} />
  )
}

export default function App() {
  const [person, setPerson] = useState<Login | null>(currentPerson)
  const [network, setNetwork] = useState<DemoNetwork>(currentNetwork)
  const pick = (l: Login) => { pickPerson(l); queryClient.clear(); setPerson(l) }
  // Another address: everything read again from there (a new frame, as for a new person).
  const pickNet = (n: DemoNetwork) => { pickNetwork(n); queryClient.clear(); setNetwork(n) }
  // A Login-as session started or ended: a new frame, everything read again as whoever the requests act as now.
  const [session, setSession] = useState<string | null>(currentImpersonation)
  useEffect(() => {
    const changed = () => { queryClient.clear(); setSession(currentImpersonation()) }
    window.addEventListener(SESSION_EVENT, changed)
    return () => window.removeEventListener(SESSION_EVENT, changed)
  }, [])
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          {/* A new person: a new frame (tabs, kept-alive pages and their state belong to who opened them). */}
          <Shell key={`${person ?? ''}@${network}#${session ?? ''}`} person={person} onPick={pick} network={network} onNetwork={pickNet} />
        </BrowserRouter>
        <AskHost />
      </ToastProvider>
    </QueryClientProvider>
  )
}
