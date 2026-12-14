import { useQuery, MutationCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AppShell, AskHost, ToastProvider, refetchOnWindowFocus, type ShellAccess, type ShellPage } from '@uniops/base-ui'
import { useState } from 'react'
import { BrowserRouter } from 'react-router-dom'
import { api, type Me } from './api'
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
  // Every base-ui component live; needs no permission (in-memory data only).
  { path: '/gallery', label: 'Components', icon: 'LayoutGrid', element: <Gallery />, section: 'Base UI' },
]

function PersonPicker({ value, onPick }: { value: Login | null; onPick: (l: Login) => void }) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="text-neutral-600">Signed in as (demo)</span>
      <select className="rounded border border-neutral-300 bg-white px-2 py-1" value={value ?? ''}
        onChange={(e) => onPick(e.target.value as Login)}>
        <option value="" disabled>Pick a person</option>
        {PEOPLE.map((p) => <option key={p.login} value={p.login}>{p.name} ({p.note})</option>)}
      </select>
    </label>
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
