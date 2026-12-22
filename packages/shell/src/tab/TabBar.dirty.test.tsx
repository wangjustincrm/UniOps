import { describe, it, expect, vi, afterEach } from 'vitest'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { TabStoreProvider } from './TabStoreContext'
import { TabBar } from './TabBar'

// ISS-0339: closing a tab with unsaved changes asks in the page, not with the
// browser's confirm().
afterEach(() => vi.restoreAllMocks())

function setup() {
  const tabs = [
    { key: '/a', title: 'Tab A', kind: 'page' as const, path: '/a', pinned: false, closable: true },
    { key: '/b', title: 'Draft B', kind: 'page' as const, path: '/b', pinned: false, closable: true, dirty: true },
  ]
  render(
    <TabStoreProvider options={{ initialTabs: tabs }}>
      <MemoryRouter initialEntries={['/a']}>
        <TabBar />
      </MemoryRouter>
    </TabStoreProvider>,
  )
}

describe('TabBar: unsaved tab', () => {
  it('asks in the page; Keep editing keeps the tab, Close tab closes it', async () => {
    const native = vi.spyOn(window, 'confirm')
    setup()
    fireEvent.click(screen.getByRole('button', { name: 'Close Draft B' }))
    expect(native).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog')).toHaveTextContent('This tab has unsaved changes. Close anyway?')

    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByText('Draft B')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Close Draft B' }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Close tab' })) })
    expect(screen.queryByText('Draft B')).not.toBeInTheDocument()
  })

  it('a saved tab closes at once', () => {
    setup()
    fireEvent.click(screen.getByRole('button', { name: 'Close Tab A' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('Tab A')).not.toBeInTheDocument()
  })
})
