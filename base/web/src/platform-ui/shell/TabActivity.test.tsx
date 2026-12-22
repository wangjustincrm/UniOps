import { act, render, screen } from '@testing-library/react'
import { useEffect, useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { TabStoreProvider, useTabStoreApi, type RouteDef, type TabStoreState } from '@uniops/shell'
import { usePageActive } from '../patterns/pageActivity'
import { useReportUnsaved } from '../primitives/unsaved'
import { TabActivity } from './TabActivity'

// A page learns whether its app tab is the shown one from the shell's store, with no change to the shell (user 2026-11-26).

const ROUTES: RouteDef[] = [
  { path: '/orders', element: null, tab: { title: 'Orders', keyStrategy: 'static' } },
  { path: '/invoices', element: null, tab: { title: 'Invoices', keyStrategy: 'static' } },
]
const Says = () => <p>{usePageActive() ? 'active' : 'kept alive'}</p>
const held: { store: { getState: () => TabStoreState } | null } = { store: null }
function Grab() {
  const api = useTabStoreApi()
  useEffect(() => { held.store = api }, [api])
  return null
}

describe('TabActivity', () => {
  it('active only while its tab is the shown one', () => {
    render(<TabStoreProvider options={{ initialTabs: [{ key: '/orders', title: 'Orders', kind: 'page', path: '/orders', closable: true },
      { key: '/invoices', title: 'Invoices', kind: 'page', path: '/invoices', closable: true }] }}>
      <Grab />
      <MemoryRouter initialEntries={['/orders']}><TabActivity routes={ROUTES}><Says /></TabActivity></MemoryRouter>
    </TabStoreProvider>)
    act(() => held.store!.getState().setActive('/orders'))
    expect(screen.getByText('active')).toBeInTheDocument()
    act(() => held.store!.getState().setActive('/invoices'))
    expect(screen.getByText('kept alive')).toBeInTheDocument()
    act(() => held.store!.getState().setActive('/orders'))
    expect(screen.getByText('active')).toBeInTheDocument()
  })

  it('outside a tab store (an embedded page): always active', () => {
    render(<MemoryRouter initialEntries={['/orders']}><TabActivity routes={ROUTES}><Says /></TabActivity></MemoryRouter>)
    expect(screen.getByText('active')).toBeInTheDocument()
  })

  it('a form with unsaved input marks its tab dirty, and only its own tab; saved, the mark goes', () => {
    function Form() {
      const [dirty, setDirty] = useState(false)
      useReportUnsaved(dirty)
      return <><button type="button" onClick={() => setDirty(true)}>type</button><button type="button" onClick={() => setDirty(false)}>save</button></>
    }
    const tabs = () => held.store!.getState().tabs
    render(<TabStoreProvider options={{ initialTabs: [{ key: '/orders', title: 'Orders', kind: 'page', path: '/orders', closable: true },
      { key: '/invoices', title: 'Invoices', kind: 'page', path: '/invoices', closable: true }] }}>
      <Grab />
      <MemoryRouter initialEntries={['/orders']}><TabActivity routes={ROUTES}><Form /></TabActivity></MemoryRouter>
      <MemoryRouter initialEntries={['/invoices']}><TabActivity routes={ROUTES}><p>other</p></TabActivity></MemoryRouter>
    </TabStoreProvider>)
    expect(tabs().map((t) => !!t.dirty)).toEqual([false, false])
    act(() => screen.getByRole('button', { name: 'type' }).click())
    expect(tabs().map((t) => !!t.dirty)).toEqual([true, false])                      // its own tab, not the other
    act(() => screen.getByRole('button', { name: 'save' }).click())
    expect(tabs().map((t) => !!t.dirty)).toEqual([false, false])
  })
})
