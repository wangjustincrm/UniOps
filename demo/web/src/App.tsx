import { useQuery, MutationCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AskHost, PermissionProvider, ToastProvider } from '@uniops/base-ui'
import { useEffect, useState } from 'react'
import { BrowserRouter } from 'react-router-dom'
import { api, type Me } from './api'
import ContactsPage from './contacts/ContactsPage'
import { Gallery } from './gallery/Gallery'
import { currentPerson, PEOPLE, pickPerson, type Login } from './devIdentity'

const queryClient: QueryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1 } },
  // A write that worked: everything on screen is read again (as in Sales).
  mutationCache: new MutationCache({ onSuccess: () => queryClient.invalidateQueries() }),
})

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

function Body({ person }: { person: Login }) {
  const me = useQuery({ queryKey: ['me', person], queryFn: () => api.get<Me>('/me') })
  if (me.isPending) return <p className="p-6 text-sm text-neutral-600">Loading…</p>
  if (me.isError) return <p role="alert" className="p-6 text-sm text-danger-700">{me.error.message}</p>
  const held = new Set(me.data.permissions)
  if (!held.has('contacts.read')) return <p className="p-6 text-sm text-neutral-700">{me.data.name} has no access to Contacts.</p>
  return (
    <PermissionProvider can={(k) => held.has(k)}>
      <ContactsPage />
    </PermissionProvider>
  )
}

/** Which page: the component gallery (#/gallery, no person needed) or the module pages. Until the AppShell lands. */
function useHashPage(): 'gallery' | 'app' {
  const read = (): 'gallery' | 'app' => (window.location.hash.startsWith('#/gallery') ? 'gallery' : 'app')
  const [page, setPage] = useState(read)
  useEffect(() => {
    const on = () => setPage(read())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  return page
}

export default function App() {
  const page = useHashPage()
  const [person, setPerson] = useState<Login | null>(currentPerson)
  const pick = (l: Login) => { pickPerson(l); queryClient.clear(); setPerson(l) }
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <div className="min-h-screen bg-neutral-50">
            <header className="flex items-center justify-between border-b border-neutral-200 bg-white px-6 py-3">
              <div className="flex items-center gap-4">
                <h1 className="text-base font-semibold">UniOps Base Demo</h1>
                <nav aria-label="Demo" className="flex gap-3 text-sm">
                  <a href="#/" aria-current={page === 'app' ? 'page' : undefined} className="text-primary-700 hover:underline">Contacts</a>
                  <a href="#/gallery" aria-current={page === 'gallery' ? 'page' : undefined} className="text-primary-700 hover:underline">Components</a>
                </nav>
              </div>
              {page === 'app' && <PersonPicker value={person} onPick={pick} />}
            </header>
            {page === 'gallery' ? <Gallery /> : (
              <main className="p-4">
                {person ? <Body key={person} person={person} /> : <p className="p-6 text-sm text-neutral-700">Pick a person to start.</p>}
              </main>
            )}
          </div>
        </BrowserRouter>
        <AskHost />
      </ToastProvider>
    </QueryClientProvider>
  )
}
