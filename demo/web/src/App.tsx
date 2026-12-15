import { useQuery, MutationCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AppShell, AskHost, Cluster, RolesPage, Select, Text, ToastProvider, UsersPage, refetchOnWindowFocus, type ShellAccess, type ShellPage } from '@uniops/base-ui'
import { useState } from 'react'
import { BrowserRouter } from 'react-router-dom'
import { api, identity, type Me } from './api'
import ContactsPage from './contacts/ContactsPage'
import HomePage from './HomePage'
import { Gallery } from './gallery/Gallery'
import { currentPerson, PEOPLE, pickPerson, type Login } from './devIdentity'

const queryClient: QueryClient = new QueryClient({
  // Window focus refetches only failed queries (base-ui shell/recoverFailedQueries).
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus } },
  // A write that worked: everything on screen is read again (as in Sales).
  mutationCache: new MutationCache({ onSuccess: () => queryClient.invalidateQueries() }),
})

/** The demo's pages, declared once: the shell builds the menu, the routes and the tabs from them. */
const PAGES: ShellPage[] = [
  { path: '/home', label: 'Home', icon: 'Home', permission: 'contacts.read', element: <HomePage />, section: 'Demo' },
  { path: '/contacts', label: 'Contacts', icon: 'Users', permission: 'contacts.read', element: <ContactsPage />, section: 'Records' },
  // The base's identity screens (base-ui identity/), over the demo's own API client: who may sign in, what each role may do.
  { path: '/users', label: 'Users', icon: 'UserCog', permission: 'identity.users.read', element: <UsersPage client={identity} />, section: 'Administration' },
  { path: '/roles', label: 'Roles', icon: 'ShieldCheck', permission: 'identity.roles.read', element: <RolesPage client={identity} />, section: 'Administration' },
  // Every base-ui component live; needs no permission (in-memory data only).
  { path: '/gallery', label: 'Components', icon: 'LayoutGrid', element: <Gallery />, section: 'Base UI' },
]

function PersonPicker({ value, onPick }: { value: Login | null; onPick: (l: Login) => void }) {
  return (
    <Cluster gap={2} size="sm">
      <Text tone="muted">Signed in as (demo)</Text>
      <Select aria-label="Signed in as (demo)" value={value} placeholder="Pick a person" className="w-72"
        onChange={(v) => { if (v) onPick(v as Login) }}
        options={PEOPLE.map((p) => ({ value: p.login, label: `${p.name} (${p.note})` }))} />
    </Cluster>
  )
}

function Shell({ person, onPick }: { person: Login | null; onPick: (l: Login) => void }) {
  const me = useQuery({ queryKey: ['me', person], queryFn: () => api.get<Me>('/me'), enabled: person !== null })
  const picker = <PersonPicker value={person} onPick={onPick} />
  const access: ShellAccess = person === null
    ? { status: 'blocked', title: 'Pick a person to start.', detail: picker }
    : me.isPending ? { status: 'loading' }
      : me.isError ? { status: 'error', message: me.error.message, unreachable: me.error instanceof TypeError, retry: () => void me.refetch(), retrying: me.isFetching }
        : { status: 'ready', can: (k) => me.data.permissions.includes(k) }
  return (
    <AppShell appName="Base Demo" appId="demo" pages={PAGES} access={access} headerSlot={picker}
      user={me.data ? { id: me.data.user_id, name: me.data.name, detail: me.data.permissions.join(', ') } : undefined}
      noAccessHint={<>Pick another person: {picker}</>} />
  )
}

export default function App() {
  const [person, setPerson] = useState<Login | null>(currentPerson)
  const pick = (l: Login) => { pickPerson(l); queryClient.clear(); setPerson(l) }
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          {/* A new person: a new frame (tabs, kept-alive pages and their state belong to who opened them). */}
          <Shell key={person ?? ''} person={person} onPick={pick} />
        </BrowserRouter>
        <AskHost />
      </ToastProvider>
    </QueryClientProvider>
  )
}
