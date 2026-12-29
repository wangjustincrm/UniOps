import { useQuery, MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AllTasksPage, AppShell, ConnectionsPage, createConnectionsClient, createFilesClient, FilesPage, filesHealthLinks, RunLogPage, RunsPage, RUN_RECORD_TYPE, AskHost, AUDIT_HELP, AuditLogPage, createTasksClient, MY_TASK_COUNT_KEY, MyTasksPage, TASK_HELP, changePasswordAction, useAskMeForCode, Cluster, Collapsible, HelpProvider, PLATFORM_HELP, createAuditLogClient, createHealthClient, createIdentityMoveClient, createViewsClient, HealthPage, IdentityMovePage, RecordNavContext, useCan, IMPERSONATION_MINE_KEY, ImpersonationBanner, OrgUnitsPage, RolesPage, Select, SignInProviderPage, Text, ToastProvider, UsersPage, ViewsProvider, businessErrorOf, refetchOnWindowFocus, retryUnlessSignedOut, sessionAccess, signInFailedAccess, signOut, useSessionState, whyNotFromMe, type RecordKey, type RecordNav, type ShellAccess, type ShellPage } from '@uniops/base-ui'
import { useEffect, useMemo, useRef, useState } from 'react'
import { BrowserRouter, useNavigate } from 'react-router-dom'
import { api, identity, identityPolls, session, taskPolls, type Me } from './api'
import ContactsPage from './contacts/ContactsPage'
import ContactWorkflowPage from './contacts/ContactWorkflowPage'
import HomePage from './HomePage'
import { Gallery } from './gallery/Gallery'
import { currentNetwork, NETWORKS, pickNetwork, type DemoNetwork } from './devNetwork'
import { currentPerson, devPeople, keepImpersonation, pickPerson, setDevMode, type DevPerson } from './devPerson'

// The frame: a new one (every tab, kept-alive page and cached answer dropped) whenever whom the requests act as
// changes (a Login-as started or ended, here or in another tab, or a network picked): App keys the shell on it.
const FRAME_EVENT = 'demo-frame'
const newFrame = () => window.dispatchEvent(new Event(FRAME_EVENT))

// A Login-as session the server ended (Back elsewhere, expired, rights changed): the app reads everything again as the
// real person and the banner goes (with the sign-in, Login-as rides on the session; with the dev header, the page
// forgets the session it sent).
const ended = (e: unknown) => { if (businessErrorOf(e)?.code === 'impersonation.ended') { keepImpersonation(null); newFrame() } }

const queryClient: QueryClient = new QueryClient({
  // Window focus refetches only failed queries (base-ui shell/recoverFailedQueries). A 401 is never retried: the
  // session is over and the page says so (P1.3 §6: no loop).
  defaultOptions: { queries: { retry: retryUnlessSignedOut, refetchOnWindowFocus } },
  queryCache: new QueryCache({ onError: ended }),
  // A write that worked: everything on screen is read again (as in Sales).
  mutationCache: new MutationCache({ onSuccess: () => queryClient.invalidateQueries(), onError: ended }),
})

const auditLog = createAuditLogClient(api)
const health = createHealthClient(api)
// The identity import's dry run (read only): the demo wires no source, so it answers move.no_source and the page says so.
const identityMove = createIdentityMoveClient(api)
// The lists' saved views and table settings (demo_app/lists.py): only Contacts, All tasks, Connections, Files, Runs and the Run log keep them, so only their
// pages get the provider (another list would ask /views for a list the server does not know: 422).
const views = createViewsClient(api)
// Tasks (docs/design/tasks.md §7): My tasks for everyone, All tasks for tasks.read
const tasks = createTasksClient(api)
// Connections (docs/design/connections.md): the in-memory fake SFTP server only; no real network gateway in the demo
const connections = createConnectionsClient(api)
// The file register (docs/design/file-register.md): the files the Partner connection reads, the runs, the run log
const files = createFilesClient(api)

// The record types with a page here (its record route): a change of one links to it; any other is named only.
// 'runs.run' (RUN_RECORD_TYPE) is web only: JobRun is no server record type; the Runs page checks the read itself.
const RECORD_PAGES: Record<string, string> = { 'contacts.contact': '/contacts', 'connections.connection': '/connections', 'files.file': '/files', [RUN_RECORD_TYPE]: '/runs' }
const recordHref = (r: RecordKey) => (RECORD_PAGES[r.type] ? `${RECORD_PAGES[r.type]}/${encodeURIComponent(String(r.key))}` : null)

const AUDIT_HELP_LAYERS = [PLATFORM_HELP, AUDIT_HELP]
const TASK_HELP_LAYERS = [PLATFORM_HELP, TASK_HELP]

/** A record named on the page opens on its own page (the record types with one: RECORD_PAGES). */
function useRecordNav(): RecordNav {
  const navigate = useNavigate()
  return useMemo<RecordNav>(() => ({
    href: recordHref, open: (r) => { const to = recordHref(r); if (to) navigate(to) }, isOpen: () => false, subscribe: () => () => {},
  }), [navigate])
}

/** Files, with a file's Log tab for whom may read the runs; a linked record, a log line's run and file open on their pages. */
function FilesScreen() {
  return <RecordNavContext.Provider value={useRecordNav()}><FilesPage client={files} runsReadable={useCan('runs.read')} /></RecordNavContext.Provider>
}

/** The Run log: a line's run and file open on their pages, for whom may read them. */
function RunLogScreen() {
  return <RecordNavContext.Provider value={useRecordNav()}><RunLogPage client={files} /></RecordNavContext.Provider>
}

/** My tasks or All tasks, with their help; the record a task is about opens on its page. */
function TasksScreen({ all }: { all?: boolean }) {
  return (
    <HelpProvider layers={TASK_HELP_LAYERS}>
      <RecordNavContext.Provider value={useRecordNav()}>
        {all ? <ViewsProvider client={views}><AllTasksPage client={tasks} /></ViewsProvider> : <MyTasksPage client={tasks} />}
      </RecordNavContext.Provider>
    </HelpProvider>
  )
}

/** The audit log with the tabs this person has: Changes (audit.read), Requests (audit.requests.read). A changed
 *  record opens on its own page, and the page has its help (both only here: the rest of the demo is as it was). */
function AuditLogScreen() {
  const nav = useRecordNav()
  return (
    <HelpProvider layers={AUDIT_HELP_LAYERS}>
      <RecordNavContext.Provider value={nav}>
        <AuditLogPage client={auditLog} changes={useCan('audit.read')} requests={useCan('audit.requests.read')}
          security={useCan('audit.security.read')} />
      </RecordNavContext.Provider>
    </HelpProvider>
  )
}

/** Users, with Login-as: once started, the app acts as the person from their own Home ("/" lands on the first page
 *  they may open: ux §7 M3), not from the administrator's screen they no longer may hold. */
function UsersScreen() {
  const navigate = useNavigate()
  return <UsersPage client={identity} onLoginAs={(s) => { keepImpersonation(s.session_id); navigate('/'); newFrame() }} />
}

/** The demo's pages, declared once: the shell builds the menu, the routes and the tabs from them. */
const PAGES: ShellPage[] = [
  { path: '/home', label: 'Home', icon: 'Home', permission: 'contacts.read', element: <HomePage />, section: 'Demo' },
  // record: the open contact is in the address (/contacts/42): a reload or a link opens it (UX round 4 M2)
  // My tasks: every signed-in person's (no key); the number beside it is their own overdue and due-today tasks (Shell).
  // Not where "/" lands: who has another page still starts on it (the Auditor on the audit log)
  { path: '/my-tasks', label: 'My tasks', icon: 'ListChecks', element: <TasksScreen />, section: 'Demo', landing: false },
  { path: '/contacts', label: 'Contacts', icon: 'Users', permission: 'contacts.read', element: <ViewsProvider client={views}><ContactsPage /></ViewsProvider>, section: 'Records', record: 'id' },
  // The base's identity screens (base-ui identity/), over the demo's own API client: who may sign in, what each role may do.
  // record: /users/7 opens that person (where "End this session" returns, ux §7 M3)
  { path: '/users', label: 'Users', icon: 'UserCog', permission: 'identity.users.read', element: <UsersScreen />, section: 'Administration', record: 'id' },
  { path: '/roles', label: 'Roles', icon: 'ShieldCheck', permission: 'identity.roles.read', element: <RolesPage client={identity} />, section: 'Administration' },
  { path: '/org-units', label: 'Organization units', icon: 'Building2', permission: 'identity.org_units.read', element: <OrgUnitsPage client={identity} />, section: 'Administration' },
  // The contacts' workflow (components.md §5): its states and steps, and the roles that may take each; read-only.
  { path: '/workflow', label: 'Workflow', icon: 'Workflow', permission: 'identity.roles.read', element: <ContactWorkflowPage />, section: 'Administration' },
  // The sign-in provider (provider slice 5): its signing keys and modules, read-only; "Rotate now" with its own key.
  { path: '/sign-in-provider', label: 'Sign-in provider', icon: 'KeyRound', permission: 'identity.provider.read', element: <SignInProviderPage client={identity} />, section: 'Administration' },
  // Identity import: the dry run of a move from identity-api (read only; apply is a CLI step). Its read needs both keys.
  { path: '/identity-import', label: 'Identity import', icon: 'ArrowRightLeft', permission: 'identity.users.manage', alsoNeeds: ['identity.roles.manage'],
    element: <IdentityMovePage client={identityMove} />, section: 'Administration' },
  // All tasks (tasks.read, the administrator's): everyone's; Reassign, Change due date, Dismiss with tasks.manage
  { path: '/tasks', label: 'All tasks', icon: 'ClipboardList', permission: 'tasks.read', element: <TasksScreen all />, section: 'Administration' },
  // The audit log (audit-log note slices 1–2): Changes for audit.read (the administrator: what they can read; Ada: all),
  // Requests for the Auditor (audit.requests.read); never exported. The Requests tab is always with audit.read here.
  { path: '/audit-log', label: 'Audit log', icon: 'ScrollText', permission: 'audit.read', element: <AuditLogScreen />, section: 'Administration' },
  // Connections (gaps 5-6): connections.read to see, .run to Test and Run now, .manage to change (Dan, the administrator)
  { path: '/connections', label: 'Connections', icon: 'Plug', permission: 'connections.read', element: <ViewsProvider client={views}><ConnectionsPage client={connections} prefix="DEMO" /></ViewsProvider>, section: 'Administration', record: 'id' },
  // The file register (gaps 7+11): files.read for Files (files.content.read for the original, files.retry for Read
  // again / Ignore), runs.read for Runs and the Run log: the files clerk's, Dan's and the administrator's
  { path: '/files', label: 'Files', icon: 'Files', permission: 'files.read', element: <ViewsProvider client={views}><FilesScreen /></ViewsProvider>, section: 'Administration', record: 'id' },
  { path: '/runs', label: 'Runs', icon: 'History', permission: 'runs.read', element: <ViewsProvider client={views}><RunsPage client={files} /></ViewsProvider>, section: 'Administration', record: 'id' },
  { path: '/run-log', label: 'Run log', icon: 'FileText', permission: 'runs.read', element: <ViewsProvider client={views}><RunLogScreen /></ViewsProvider>, section: 'Administration' },
  // Health (phase 2 gap 11): system.health.read, the administrator's (the seed); not the Auditor's. Read-only.
  { path: '/health', label: 'Health', icon: 'HeartPulse', permission: 'system.health.read', element: <HealthPage client={health} checkLinks={{ 'identity.unheld': { to: '/roles', label: 'Open Roles' }, files: filesHealthLinks() }} />, section: 'Administration' },
  // Every base-ui component live (in-memory data only): for those who build the system, so shown to administrators
  // only (UX round 4 L3); the key is the one the Roles screen needs.
  { path: '/gallery', label: 'Components', icon: 'LayoutGrid', permission: 'identity.roles.read', element: <Gallery />, section: 'Base UI' },
]

/** DEV ONLY: where the requests come from (P1.1b §10): the identity screens count only from the intranet. Shown only
 *  where the server takes a pretended address (/me's network.override). */
function NetworkPicker({ value, onPick }: { value: DemoNetwork; onPick: (n: DemoNetwork) => void }) {
  return (
    <Cluster gap={2} size="sm">
      <Text tone="muted" title="Demo only: the server treats your requests as coming from the network you pick, so you can try what works where.">
        Pretend network (demo only)
      </Text>
      <Select aria-label="Pretend network (demo only)" value={value} className="w-full sm:w-72"
        onChange={(v) => { if (v) onPick(v as DemoNetwork) }}
        options={NETWORKS.map((n) => ({ value: n.value, label: n.label }))} />
    </Cluster>
  )
}

/** DEV ONLY, until the UniOps provider exists: who the requests act as, with the dev header (devPerson.ts). Shown
 *  only where the server lists its people (GET /dev/people). */
function PersonPicker({ people, value, onPick }: { people: DevPerson[]; value: string | null; onPick: (login: string) => void }) {
  return (
    <Cluster gap={2} size="sm">
      <Text tone="muted" title="Demo only: no password; the server acts as the person you pick, with their roles.">
        Signed in as (demo only)
      </Text>
      <Select aria-label="Signed in as (demo only)" value={value} placeholder="Pick a person" className="w-full sm:w-72"
        onChange={(v) => { if (v) onPick(v) }}
        options={people.map((p) => ({ value: p.login, label: p.name }))} />
    </Cluster>
  )
}

// Where the demo's people and their passwords are, for the screens before signing in.
const PEOPLE_HINT = 'This is a demo: ask the person who runs it which sign-in to use (they are listed on the demo machine, in .devstack/users.txt).'

function Shell({ network, onNetwork, people, person, onPerson }: {
  network: DemoNetwork; onNetwork: (n: DemoNetwork) => void
  people: DevPerson[] | null | undefined; person: string | null; onPerson: (login: string | null) => void
}) {
  const state = useSessionState(session)
  const failedPage = window.location.pathname === '/auth/failed'  // where the server sends a failed sign-in (§6.5)
  const reading = people !== undefined && (people ? person !== null : !failedPage)
    && (state === 'unknown' || state === 'signed_in')  // the app reads only while signed in
  const me = useQuery({
    queryKey: ['me', network], enabled: reading,
    queryFn: async () => { const m = await api.get<Me>('/me'); session.set('signed_in'); return m },
  })
  // the number beside My tasks: the person's own overdue and due today, asked every minute in the background (and
  // after Done)
  const count = useQuery({ queryKey: MY_TASK_COUNT_KEY, queryFn: taskPolls.count, enabled: reading && state === 'signed_in', refetchInterval: 60_000 })
  const due = (count.data?.overdue ?? 0) + (count.data?.today ?? 0)
  const pages = useMemo(() => PAGES.map((p) => (p.path === '/my-tasks' && due > 0
    ? { ...p, count: due, countLabel: 'overdue or due today' } : p)), [due])
  const netPicker = me.data?.network?.override ? <NetworkPicker value={network} onPick={onNetwork} /> : null
  const personPicker = people ? <PersonPicker people={people} value={person} onPick={onPerson} /> : null
  const header = personPicker || netPicker ? <Cluster gap={4}>{personPicker}{netPicker}</Cluster> : null
  const seen = me.data?.network
  const where = seen ? `${seen.ip ?? 'unknown address'} · ${seen.zones.length ? seen.zones.join(', ') : 'no network zone'}` : null
  // With the dev header: nobody picked yet, or the one picked refused (deactivated, gone): the picker, no "Sign in".
  const devBlocked: ShellAccess | null = !people ? null
    : person === null ? { status: 'blocked', title: 'UniOps Base demo: choose who you are to try it.', detail: personPicker }
      : state === 'inactive' ? { status: 'blocked', title: 'This person is deactivated: pick another.', detail: personPicker }
        : state !== 'unknown' && state !== 'signed_in' ? { status: 'blocked', title: 'This person cannot sign in: pick another.', detail: personPicker }
          : null
  const signedOut = people ? devBlocked
    : failedPage ? signInFailedAccess() : sessionAccess(state, { appName: 'the UniOps Base demo', detail: PEOPLE_HINT })
  const access: ShellAccess = people === undefined ? { status: 'loading' } : signedOut
    ?? (me.isPending ? { status: 'loading' }
      : me.isError ? { status: 'error', message: me.error.message, unreachable: me.error instanceof TypeError, retry: () => void me.refetch(), retrying: me.isFetching }
        : { status: 'ready', can: (k) => me.data.permissions.includes(k), whyNot: whyNotFromMe(me.data) })
  // A Login-as session of this person's (ux §7 H5): it rides on the sign-in session, so every tab acts as the target
  // and every banner can end it. Asked every 30 s (a background request: it never keeps an idle session alive) and on
  // returning to the tab, so a session started, ended or expired elsewhere shows here too.
  const navigate = useNavigate()
  const mine = useQuery({ queryKey: IMPERSONATION_MINE_KEY, queryFn: identityPolls.myImpersonation,
    enabled: reading && state === 'signed_in', refetchInterval: 30_000, refetchOnWindowFocus: 'always' })
  // Started or ended in another tab: a newer answer of `mine` that disagrees with /me reads /me again (once per
  // answer); a change of whom /me acts as then starts a new frame. Never more: two answers that stay out of step only
  // cost a /me every 30 s, not a loop.
  const acting = me.data ? (me.data.impersonator?.session_id ?? null) : undefined
  const asked = useRef(0)
  useEffect(() => {
    if (acting === undefined || !mine.isSuccess || mine.dataUpdatedAt <= me.dataUpdatedAt || asked.current === mine.dataUpdatedAt) return
    asked.current = mine.dataUpdatedAt
    if ((acting !== null) !== (mine.data !== null)) void me.refetch()
  }, [acting, mine.isSuccess, mine.dataUpdatedAt, mine.data, me])
  const first = useRef(acting)
  useEffect(() => {
    if (acting === undefined) return
    if (first.current === undefined) { first.current = acting; return }
    if (first.current !== acting) newFrame()
  }, [acting])
  // "End this session": it ends on the server (also when it already has: a 403 impersonation.ended), and the
  // administrator is back on that person's record in Users (ux §7 M3).
  const end = async () => {
    const target = mine.data?.target_id ?? null
    try { await identity.endImpersonation() } finally {
      keepImpersonation(null)
      if (target) navigate(`/users/${target}`)
      newFrame()
    }
  }
  // "Ask me for a sign-in code": your own, ON only. As "Change password": only when signed in through the provider
  // (the code is its step; not with the dev header) and not during a Login-as (the server refuses it then too)
  const askMe = useAskMeForCode(identity, state === 'signed_in' && people === null && !!me.data && !me.data.impersonator)  // null: the sign-in
  return (
    <>
    <AppShell appName="Base Demo" appId="demo" pages={pages} access={access} headerSlot={header}
      // with the dev header a Login-as is this tab's only: another tab of the person's says so and can end it
      banner={<ImpersonationBanner me={me.data} elsewhere={people ? mine.data ?? null : null} onEnd={end} />}
      user={me.data ? { id: me.data.user_id, name: me.data.name, detail: <PersonDetail me={me.data} where={where} /> } : undefined}
      // "Change password" only when signed in through the provider (not with the dev header), and not during a
      // Login-as (the provider's session is the administrator's own: it would change theirs)
      userActions={me.data ? [...(people || me.data.impersonator ? [] : [changePasswordAction()]),
        ...(askMe.action ? [askMe.action] : []),
        { label: 'Sign out', onSelect: people ? () => onPerson(null)
          : () => { void signOut(session).finally(() => queryClient.clear()) } }] : undefined}
      noAccessHint={header ? <>Pick another {personPicker ? 'person or network' : 'network'}: {header}</> : undefined} />
    {askMe.dialog}
    </>
  )
}

export default function App() {
  const [network, setNetwork] = useState<DemoNetwork>(currentNetwork)
  // With the dev header: another person (or none) is a new frame, read from the start as them.
  const [person, setPerson] = useState<string | null>(currentPerson)
  const pick = (login: string | null) => { pickPerson(login); session.set('unknown'); queryClient.clear(); setPerson(login) }
  // The dev header or the sign-in, asked once before anything else (a list: the dev header; else the sign-in).
  // (a failed sign-in's page is the sign-in's: nothing asked)
  const [people, setPeople] = useState<DevPerson[] | null | undefined>(() => (window.location.pathname === '/auth/failed' ? null : undefined))
  useEffect(() => {
    if (people !== undefined) return
    let live = true
    void devPeople().then((p) => { if (live) { setDevMode(p !== null); setPeople(p) } })
    return () => { live = false }
  }, [people])
  // Another address: everything read again from there (a new frame).
  const pickNet = (n: DemoNetwork) => { pickNetwork(n); queryClient.clear(); setNetwork(n) }
  // A Login-as started or ended (here, in another tab, or by the server): a new frame, everything read again as
  // whoever the requests act as now.
  const [frame, setFrame] = useState(0)
  useEffect(() => {
    const changed = () => { queryClient.clear(); setFrame((f) => f + 1) }
    window.addEventListener(FRAME_EVENT, changed)
    return () => window.removeEventListener(FRAME_EVENT, changed)
  }, [])
  // Signed out (expired, deactivated, signed out here): nothing more is asked (§6: requests stop until a sign-in).
  const state = useSessionState(session)
  useEffect(() => {
    if (state !== 'unknown' && state !== 'signed_in') void queryClient.cancelQueries()
  }, [state])
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <Shell key={`${person ?? ''}@${network}#${frame}`} network={network} onNetwork={pickNet} people={people} person={person} onPerson={pick} />
        </BrowserRouter>
        <AskHost />
      </ToastProvider>
    </QueryClientProvider>
  )
}

/** Under the name in the person menu: the roles in plain words and the network; the raw keys only behind
 *  "Details (for admins)", as on Home (UX round 4 M1). */
function PersonDetail({ me, where }: { me: Me; where: string | null }) {
  const roles = me.roles ?? []
  return (
    <div className="space-y-1.5">
      <p>{roles.length ? `Roles: ${roles.join(', ')}` : 'No roles'}</p>
      {where && <p>{where}</p>}
      {me.permissions.length > 0 && (
        <Collapsible title="Details (for admins)" className="text-neutral-700">
          <ul aria-label="Your permissions" className="space-y-0.5 px-3 pb-2">
            {me.permissions.map((k) => <li key={k}><code>{k}</code></li>)}
          </ul>
        </Collapsible>
      )}
    </div>
  )
}
