import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Link, MemoryRouter, useLocation } from 'react-router-dom'
import { ActionButton } from '../patterns/ActionButton'
import { AskHost } from '../patterns/AskHost'
import { useCan } from '../patterns/permissions'
import { AppShell, useShellNav, type AppShellProps, type ShellAccess } from './AppShell'
import { routesOf, type ShellPage } from './pages'
import { tabSession, useTabSession } from './tabSession'
import { useRecordRoute } from '../patterns/recordRoute'

// The app's frame, made generic from the first module's AppLayout: a module declares its pages once; the shell builds
// the menu (filtered by permission), the tabs (keep-alive), the header with the person's menu, and the providers.

function Counter({ name }: { name: string }) {
  const [n, setN] = useState(0)
  return <><h1>{name}</h1><button type="button" onClick={() => setN(n + 1)}>{name} clicked {n}</button></>
}
function WriteButton() {
  return useCan('people.manage') ? <button type="button">New person</button> : <p>read only</p>
}
function Where() { return <p data-testid="where">{useLocation().pathname}</p> }

const PAGES: ShellPage[] = [
  { path: '/home', label: 'Home', icon: 'Home', permission: 'people.read', element: <Counter name="Home" />, section: 'Start' },
  { path: '/people', label: 'People', icon: 'Users', permission: 'people.read', element: <><Counter name="People" /><WriteButton /></>, section: 'Records' },
  { path: '/settings', label: 'Settings', icon: 'Settings', permission: 'people.manage', element: <h1>Settings</h1>, section: 'Admin' },
  { path: '/people/:id', label: 'Person', nav: false, key: 'param', param: 'id', title: (p) => `Person ${p.id}`, permission: 'people.read',
    element: <h1>One person</h1> },
]
const READER = new Set(['people.read'])
const ADMIN = new Set(['people.read', 'people.manage'])
const ready = (held: Set<string>): ShellAccess => ({ status: 'ready', can: (k) => held.has(k) })

function app(access: ShellAccess, at = '/', extra: Partial<AppShellProps> = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[at]}>
        <AskHost />
        <AppShell appName="People" appId="test" pages={PAGES} access={access} embedded={false}
          user={{ id: 'u1', name: 'Ava Admin', detail: 'Administrator' }} {...extra} />
        <Where />
      </MemoryRouter>
    </QueryClientProvider>)
}
const menu = () => screen.getByRole('navigation', { name: 'People menu' })
const menuLinks = () => within(menu()).getAllByRole('link').map((a) => a.textContent)
const tabs = () => screen.getAllByRole('tab').map((t) => t.textContent)

afterEach(() => tabSession.reset())

describe('the menu', () => {
  it('lists only the pages the person may open, under their sections; a record page never', () => {
    app(ready(READER))
    expect(menuLinks()).toEqual(['Home', 'People'])
    expect(within(menu()).getByText('Start')).toBeInTheDocument()
    expect(within(menu()).queryByText('Admin')).toBeNull()
  })

  it('admission: with the permission the page is listed too', () => {
    app(ready(ADMIN))
    expect(menuLinks()).toEqual(['Home', 'People', 'Settings'])
    expect(within(menu()).getByText('Admin')).toBeInTheDocument()
  })

  it('"/" lands on the first page the person may see, as the pinned first tab', async () => {
    app(ready(READER))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/home'))
    expect(tabs()).toEqual(['Home'])
    expect(screen.getByRole('tab', { name: 'Home' })).not.toHaveAttribute('aria-keyshortcuts', 'Delete Shift+F10')  // pinned: no Delete
  })

  it('a page for everyone with landing: false is listed first but lands only someone with nothing else', async () => {
    const inbox: ShellPage = { path: '/inbox', label: 'Inbox', icon: 'Inbox', element: <h1>Inbox</h1>, section: 'Start', landing: false }
    const pages = [inbox, ...PAGES]
    const first = app(ready(READER), '/', { pages })
    expect(menuLinks()).toEqual(['Inbox', 'Home', 'People'])
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/home'))  // deny: not where it lands
    expect(tabs()).toEqual(['Home'])
    first.unmount(); tabSession.reset()
    app(ready(new Set()), '/', { pages })
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/inbox'))  // admit: the only page
  })
})

describe('a page the person may not open', () => {
  it('opened by its address: "no access" in its place, not the page', async () => {
    app(ready(READER), '/settings')
    expect(await screen.findByText("You don't have access to Settings.")).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Settings' })).toBeNull()
  })

  it('admission: with the permission the same address shows the page', async () => {
    app(ready(ADMIN), '/settings')
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
  })

  it('the permission reaches every page (useCan): a reader gets no write button', async () => {
    app(ready(READER), '/people')
    expect(await screen.findByText('read only')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New person' })).toBeNull()
  })
})

describe('a page held elsewhere (a network zone, P1.1b N3)', () => {
  const OUT = 'Available only from intranet; this connection came from 203.0.113.9.'
  const away = (held: Set<string>, elsewhere: string[]): ShellAccess =>
    ({ status: 'ready', can: (k) => held.has(k), whyNot: (k) => (elsewhere.includes(k) ? OUT : null) })

  it('is listed disabled with the reason, not as a link; a key held nowhere stays hidden', async () => {
    app(away(READER, ['people.manage']))
    expect(menuLinks()).toEqual(['Home', 'People'])                  // not a link
    const entry = within(menu()).getByRole('button', { name: /Settings/ })
    expect(entry).toHaveAttribute('aria-disabled', 'true')
    expect(within(menu()).getByText(`Unavailable: ${OUT}`)).toBeInTheDocument()
    act(() => { fireEvent.click(entry) })
    expect(screen.getByTestId('where')).not.toHaveTextContent('/settings')
    // the reason is in the same render as the click (no timer, no polling): asserted at once, so load can't fail it
    expect(screen.getByRole('dialog')).toHaveTextContent(OUT)
  })

  it('shows a lock, and says why on focus (the keyboard) without a click; an entry that opens has neither', () => {
    app(away(READER, ['people.manage']))
    const entry = within(menu()).getByRole('button', { name: /Settings/ })
    expect(entry.querySelector('.lucide-lock')).not.toBeNull()
    expect(within(menu()).getByRole('link', { name: 'People' }).querySelector('.lucide-lock')).toBeNull()
    expect(screen.queryByText(OUT, { selector: 'p, div' })).toBeNull()
    act(() => entry.focus())                      // focus opens it at once: no hover delay involved
    expect(screen.getByRole('dialog')).toHaveTextContent(OUT)
    expect(entry).toHaveFocus()
    act(() => entry.blur())
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('admission: with no reason (held nowhere) the entry is not there at all', () => {
    app(ready(READER))
    expect(within(menu()).queryByRole('button', { name: /Settings/ })).toBeNull()
  })

  it('opened by its address: the reason in its place', async () => {
    app(away(READER, ['people.manage']), '/settings')
    expect(await screen.findByText('Settings is not available here.')).toBeInTheDocument()
    expect(screen.getAllByText(OUT).length).toBeGreaterThan(0)
  })

  it('"/" lands on the first page that opens, never a disabled one', async () => {
    const access: ShellAccess = { status: 'ready', can: (k) => k === 'people.manage', whyNot: (k) => (k === 'people.read' ? OUT : null) }
    app(access)
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/settings'))
    expect(tabs()).toEqual(['Settings'])
  })

  it('every page held only elsewhere: "no access from here", with the reason', () => {
    app(away(new Set(), ['people.read', 'people.manage']))
    expect(screen.getByText("You don't have access to People from here.")).toBeInTheDocument()
    expect(screen.getByText(OUT)).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).toBeNull()
  })

  it('an action of a page says it too, even one hidden when the key is missing', async () => {
    function Act() { return <ActionButton permission="people.manage" onAction={() => undefined}>Delete person</ActionButton> }
    const pages: ShellPage[] = [{ path: '/people', label: 'People', permission: 'people.read', element: <Act /> }]
    const { unmount } = app(away(READER, ['people.manage']), '/people', { pages })
    const b = await screen.findByRole('button', { name: /Delete person/ })
    expect(b).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByText(`Unavailable: ${OUT}`)).toBeInTheDocument()
    unmount()
    app(ready(READER), '/people', { pages })                          // held nowhere: hidden, as before
    await waitFor(() => expect(tabs()).toEqual(['People']))           // the page is there
    expect(screen.queryByRole('button', { name: /Delete person/ })).toBeNull()
  })
})

describe('tabs', () => {
  it('a menu entry opens its tab; a tab kept alive keeps its state when shown again', async () => {
    app(ready(READER))
    fireEvent.click(await screen.findByRole('button', { name: 'Home clicked 0' }))
    fireEvent.click(within(menu()).getByRole('link', { name: 'People' }))
    await waitFor(() => expect(tabs()).toEqual(['Home', 'People']))
    fireEvent.click(screen.getByRole('tab', { name: 'Home' }))
    expect(await screen.findByRole('button', { name: 'Home clicked 1' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'People clicked 0', hidden: true })).not.toBeVisible()  // hidden, not unmounted
  })

  it('a record page gets one tab per record, titled from its address', async () => {
    app(ready(READER), '/people/7')
    await waitFor(() => expect(tabs()).toEqual(['Home', 'Person 7']))
  })
})

describe('before the page: loading, an error, no access, blocked', () => {
  it('loading: no page, no "no access"', () => {
    app({ status: 'loading' })
    expect(screen.getByText('Loading…')).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).toBeNull()
  })

  it('a permission list that could not be read is said as such, with Try again: never as "no access"', () => {
    const retry = vi.fn()
    app({ status: 'error', unreachable: true, retry }, '/', { backLink: { href: '/portal', label: 'Back to the portal' } })
    expect(screen.getByText("Couldn't load your People permissions.")).toBeInTheDocument()
    expect(screen.getByText(/couldn't reach the server/)).toBeInTheDocument()
    expect(screen.queryByText(/You don't have access/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(retry).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('link', { name: 'Back to the portal' })).toHaveAttribute('href', '/portal')
  })

  it('a server error says what the server said', () => {
    app({ status: 'error', message: 'HTTP 500' })
    expect(screen.getByText('The server returned an error: HTTP 500')).toBeInTheDocument()
  })

  it('a person with none of the pages: "no access" to the app, with the hint', () => {
    app(ready(new Set()), '/', { noAccessHint: 'Ask for people.read.' })
    expect(screen.getByText("You don't have access to People.")).toBeInTheDocument()
    expect(screen.getByText('Ask for people.read.')).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).toBeNull()
  })

  it('blocked: the app\'s own words and action, nothing else', () => {
    const go = vi.fn()
    app({ status: 'blocked', title: 'This account is not active.', detail: 'Ask an administrator.', action: { label: 'Sign out', onClick: go } })
    expect(screen.getByRole('heading', { level: 1, name: 'This account is not active.' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))  // a real button: the screen's one action
    expect(go).toHaveBeenCalled()
    expect(screen.queryByRole('navigation')).toBeNull()
  })
})

describe('the header and the frame', () => {
  it('the person\'s menu is a disclosure (no menu role): name, detail and the app\'s actions; Esc closes it', async () => {
    const signOut = vi.fn()
    app(ready(READER), '/', { userActions: [{ label: 'Sign out', onSelect: signOut, danger: true }], headerSlot: <span>slot here</span> })
    expect(screen.getByText('slot here')).toBeInTheDocument()
    const toggle = screen.getByRole('button', { name: /Ava Admin/ })
    expect(toggle).toHaveAttribute('aria-label', 'Ava Admin')  // named where only the initials show (a phone)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const panel = screen.getByRole('group', { name: 'Ava Admin' })
    expect(toggle).toHaveAttribute('aria-controls', panel.id)
    expect(panel).toHaveTextContent('Administrator')
    expect(screen.queryByRole('menu')).toBeNull()
    expect(screen.queryByRole('menuitem')).toBeNull()
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Ava Admin' })).toBeNull())
    fireEvent.click(toggle)
    fireEvent.click(within(screen.getByRole('group', { name: 'Ava Admin' })).getByRole('button', { name: 'Sign out' }))
    expect(signOut).toHaveBeenCalledTimes(1)
  })

  it("on a phone the header's own controls fold into the person's menu (once, never twice); wider, they stay in the bar", () => {
    const phone = (on: boolean) => {
      const mm = vi.fn((q: string) => ({ matches: on && q.includes('max-width'), media: q, onchange: null,
        addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false }))
      Object.defineProperty(window, 'matchMedia', { value: mm, configurable: true, writable: true })
    }
    const had = window.matchMedia
    try {
      phone(true)
      const { unmount } = app(ready(READER), '/', { headerSlot: <label>Network<input /></label> })
      expect(screen.queryByLabelText('Network')).toBeNull()                 // not in the bar
      fireEvent.click(screen.getByRole('button', { name: /Ava Admin/ }))
      const panel = screen.getByRole('group', { name: 'Ava Admin' })
      expect(within(panel).getByLabelText('Network')).toBeInTheDocument()   // in the menu
      expect(screen.getAllByLabelText('Network')).toHaveLength(1)
      unmount(); tabSession.reset()
      phone(false)
      app(ready(READER), '/', { headerSlot: <label>Network<input /></label> })
      expect(screen.getAllByLabelText('Network')).toHaveLength(1)
      fireEvent.click(screen.getByRole('button', { name: /Ava Admin/ }))
      expect(within(screen.getByRole('group', { name: 'Ava Admin' })).queryByLabelText('Network')).toBeNull()
    } finally { Object.defineProperty(window, 'matchMedia', { value: had, configurable: true, writable: true }) }
  })

  it('the sidebar collapses to icons; the labels stay for a screen reader', () => {
    app(ready(READER))
    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }))
    expect(within(menu()).getByRole('link', { name: 'People' })).toHaveAttribute('title', 'People')
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument()
  })

  it('embedded (in another app\'s frame): only the page, no menu and no tabs', async () => {
    app(ready(READER), '/people', { embedded: true })
    expect(await screen.findByRole('heading', { name: 'People' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).toBeNull()
    expect(screen.queryByRole('tablist')).toBeNull()
  })

  it('an address the app sends elsewhere: its element instead of the frame', () => {
    app(ready(READER), '/old', { redirect: (p) => (p === '/old' ? <p>moved</p> : null) })
    expect(screen.getByText('moved')).toBeInTheDocument()
  })

  it('the record-tab cap is kept per app, read before the first render of what uses it', () => {
    localStorage.setItem('other.recordTabCap', '6')
    const seen: number[] = []
    function CapProbe() { seen.push(useTabSession((s) => s.cap)); return null }
    app(ready(READER), '/home', { appId: 'other', wrap: (children) => <><CapProbe />{children}</> })
    expect(seen[0]).toBe(6)
    expect(tabSession.get().cap).toBe(6)
    localStorage.removeItem('other.recordTabCap')
  })

  it('a page with no access is a status, not an alert', async () => {
    app(ready(READER), '/settings')
    expect(await screen.findByRole('status')).toHaveTextContent("You don't have access to Settings.")
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('what the person may do changes: the menu follows', () => {
    const { rerender } = app(ready(READER))
    expect(menuLinks()).toEqual(['Home', 'People'])
    const qc = new QueryClient()
    act(() => rerender(
      <QueryClientProvider client={qc}><MemoryRouter initialEntries={['/home']}>
        <AppShell appName="People" appId="test" pages={PAGES} access={ready(ADMIN)} embedded={false} />
      </MemoryRouter></QueryClientProvider>))
    expect(menuLinks()).toEqual(['Home', 'People', 'Settings'])
  })
})

describe('routesOf', () => {
  it('one tab spec per page: static by default, param with its name, the title function kept', () => {
    const r = routesOf(PAGES)
    expect(r[0].tab).toEqual({ title: 'Home', icon: 'Home', keyStrategy: 'static' })
    expect(r[3].tab?.keyStrategy).toBe('param')
    expect(r[3].tab?.paramName).toBe('id')
    expect(typeof r[3].tab?.title).toBe('function')
  })
})

describe('the banner slot', () => {
  it('stands above every screen, the no-access one too; nothing when the app gives none', () => {
    const band = <div role="status">Signed in as Nia (by Ivy)</div>
    const { unmount } = app(ready(new Set()), '/', { banner: band })  // a person who may open nothing
    expect(screen.getByText('Signed in as Nia (by Ivy)')).toBeInTheDocument()
    expect(screen.getByText(/You don't have access to People/)).toBeInTheDocument()
    unmount()
    app(ready(READER), '/people', { banner: band })
    expect(screen.getByText('Signed in as Nia (by Ivy)')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'People' })).toBeInTheDocument()
  })
  it('is absent without one', () => {
    app(ready(READER), '/people')
    expect(screen.queryByText(/Signed in as/)).toBeNull()
  })
})

describe('a home page lists where one can go (UX round 4 M1)', () => {
  function Places() { return <ul aria-label="Places">{useShellNav().map((p) => <li key={p.href}>{p.label}</li>)}</ul> }
  const pages = [{ ...PAGES[0]!, element: <Places /> }, ...PAGES.slice(1)]
  const places = () => within(screen.getByRole('list', { name: 'Places' })).getAllByRole('listitem').map((l) => l.textContent)

  it('the pages this person may open, as the menu has them: not one they may not', () => {
    app(ready(READER), '/home', { pages })
    expect(places()).toEqual(['Home', 'People'])                                           // deny: no Settings
  })
  it('admit: an administrator sees Settings too', () => {
    app(ready(ADMIN), '/home', { pages })
    expect(places()).toEqual(['Home', 'People', 'Settings'])
  })
})

describe('addresses (UX round 4 M2)', () => {
  function Shown() {
    const a = useRecordRoute()
    return <><p data-testid="open">{a?.id ?? 'list'}</p><button type="button" onClick={() => a?.go(8)}>open 8</button>
      <button type="button" onClick={() => a?.go(null)}>close</button></>
  }
  const pages: ShellPage[] = [PAGES[0]!, { ...PAGES[1]!, element: <Shown />, record: 'id' }, PAGES[2]!]

  it('an unknown address says "Not found, or you cannot see this", never a silent Home; a known one does not', async () => {
    app(ready(READER), '/nowhere', { pages })
    expect(await screen.findByText('Not found, or you cannot see this')).toBeInTheDocument()  // deny
    expect(screen.queryByText(/No route matched/)).toBeNull()                                 // our words only, not the shell's
    fireEvent.click(screen.getByRole('button', { name: 'Go to Home' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/home'))
    // admit: Home is shown; the shell keeps the "Not found" tab open (hidden) until it is closed
    expect(screen.getByText('Not found, or you cannot see this')).not.toBeVisible()
  })

  it("a record route: /people/7 opens the People tab with 7; go() changes the address in the same tab", async () => {
    app(ready(READER), '/people/7', { pages })
    expect(await screen.findByTestId('open')).toHaveTextContent('7')
    const before = tabs().length
    fireEvent.click(screen.getByRole('button', { name: 'open 8' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/people/8'))
    expect(screen.getByTestId('open')).toHaveTextContent('8')
    expect(tabs()).toHaveLength(before)                                                     // one tab, not one per record
    fireEvent.click(screen.getByRole('button', { name: 'close' }))
    await waitFor(() => expect(screen.getByTestId('open')).toHaveTextContent('list'))
    expect(screen.queryByText('Not found, or you cannot see this')).toBeNull()
  })

  it('a link to another record while that tab shows one opens the linked record, not the old one', async () => {
    const withLink: ShellPage[] = [{ ...PAGES[0]!, element: <Link to="/people/9">person 9</Link> }, ...pages.slice(1)]
    app(ready(READER), '/people/7', { pages: withLink })
    expect(await screen.findByTestId('open')).toHaveTextContent('7')
    fireEvent.click(within(menu()).getByRole('link', { name: 'Home' }))
    fireEvent.click(await screen.findByRole('link', { name: 'person 9' }))
    await waitFor(() => expect(screen.getByTestId('open')).toHaveTextContent('9'))           // deny: not the old 7
  })
})
