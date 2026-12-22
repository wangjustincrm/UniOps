import { describe, it, expect } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { TabStoreProvider, useTabStoreApi } from './TabStoreContext'
import { TabBar } from './TabBar'
import { TabHost } from './TabHost'
import { useTabSaved } from './TabPane'
import { deriveTabMeta } from './routeTable'
import type { RouteDef, TabMeta } from './types'

// ISS-0392 / PORTAL.md UI-TAB-002: a form tab with unsaved changes asks before
// it is closed. The tab is marked by the user's first edit in the page.

function Controlled() {
  const [v, setV] = useState('')
  return <input aria-label="Title" value={v} onChange={(e) => setV(e.target.value)} />
}
function Form() {
  const saved = useTabSaved()
  return (
    <div>
      <input aria-label="Description" />
      <select aria-label="Unit" defaultValue="ea"><option value="ea">ea</option><option value="pcs">pcs</option></select>
      <input aria-label="Find a part" data-unsaved-ignore />
      <Controlled />
      <button type="button" onClick={saved}>Save</button>
    </div>
  )
}
function List() {
  return <input aria-label="Search" />
}

const routes: RouteDef[] = [
  { path: '/pr/new', element: <Form />, tab: { title: 'New PR', keyStrategy: 'static', guardUnsaved: true } },
  { path: '/pr', element: <List />, tab: { title: 'Purchase Requisitions', keyStrategy: 'static' } },
]
const formTab = deriveTabMeta(routes, '/pr/new') as TabMeta
const listTab = deriveTabMeta(routes, '/pr') as TabMeta

function Probe() {
  const api = useTabStoreApi()
  return (
    <>
      <button type="button" onClick={() => api.getState().setActive('/pr')}>show-list</button>
      <button type="button" onClick={() => api.getState().setActive('/pr/new')}>show-form</button>
    </>
  )
}

function setup(active: string = formTab.key) {
  render(
    <TabStoreProvider options={{ initialTabs: [listTab, formTab] }}>
      <MemoryRouter initialEntries={[active]}>
        <TabBar />
        <Probe />
        <div style={{ position: 'relative' }}><TabHost routes={routes} /></div>
      </MemoryRouter>
    </TabStoreProvider>,
  )
  fireEvent.click(screen.getByRole('button', { name: active === listTab.key ? 'show-list' : 'show-form' }))
}

/** A user edit; the tab is marked right after the event (see TabPane). */
async function edit(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
}

describe('TabPane: unsaved changes of a form tab', () => {
  it('carries guardUnsaved from the route into the tab', () => {
    expect(formTab.guardUnsaved).toBe(true)
    expect(listTab.guardUnsaved).toBeUndefined()
  })

  it('closes an untouched form at once', () => {
    setup()
    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('New PR')).not.toBeInTheDocument()
  })

  it('asks after typing; Keep editing keeps what was typed', async () => {
    setup()
    await edit('Description', 'Bearings')
    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('This tab has unsaved changes. Close anyway?')
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }))
    expect(screen.getByLabelText('Description')).toHaveValue('Bearings')

    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Close tab' })) })
    expect(screen.queryByText('New PR')).not.toBeInTheDocument()
  })

  it('the first key typed in a controlled field is kept', async () => {
    setup()
    await edit('Title', 'H')
    expect(screen.getByLabelText('Title')).toHaveValue('H')
    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('a choice in a select counts as an edit', async () => {
    setup()
    await edit('Unit', 'pcs')
    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('a field marked data-unsaved-ignore does not count', async () => {
    setup()
    await edit('Find a part', 'SKF')
    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('after useTabSaved the tab closes without asking', async () => {
    setup()
    await edit('Description', 'Bearings')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    fireEvent.click(screen.getByRole('button', { name: 'Close New PR' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('New PR')).not.toBeInTheDocument()
  })

  it('a page without guardUnsaved never asks (list filters, search)', async () => {
    setup(listTab.key)
    await edit('Search', 'x')
    fireEvent.click(screen.getByRole('button', { name: 'Close Purchase Requisitions' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('Purchase Requisitions')).not.toBeInTheDocument()
  })
})
