import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { UserMenu } from './chrome'

// ISS-0277: the open user menu was drawn inside the topbar, so later page
// content (sticky table headers, filter bars) was painted over it. It now
// renders into <body> with position: fixed, like every other dropdown.
function renderInHeader(onSelect = vi.fn()) {
  render(
    <MemoryRouter>
      <header data-testid="topbar" className="relative z-10">
        <UserMenu name="Ann Lee" items={[{ label: 'Profile', onSelect }]} onSignOut={() => {}} />
      </header>
    </MemoryRouter>,
  )
  fireEvent.click(screen.getByRole('button', { name: /Ann Lee/ }))
  return onSelect
}

describe('UserMenu panel (ISS-0277)', () => {
  it('opens outside the topbar, directly under <body>, fixed and above page content', () => {
    renderInHeader()
    const menu = screen.getByRole('menu')
    expect(screen.getByTestId('topbar').contains(menu)).toBe(false)
    expect(menu.parentElement).toBe(document.body)
    expect(menu.style.position).toBe('fixed')
    expect(menu.className).toContain('z-40')
  })

  it('a click on an item still runs it and closes the menu', () => {
    const onSelect = renderInHeader()
    const item = screen.getByRole('menuitem', { name: 'Profile' })
    fireEvent.mouseDown(item)
    fireEvent.click(item)
    expect(onSelect).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('a press inside the panel does not close it; outside does; Escape does', () => {
    renderInHeader()
    fireEvent.mouseDown(screen.getByRole('menu'))
    expect(screen.getByRole('menu')).toBeTruthy()
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Ann Lee/ }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('the trigger button toggles it closed again', () => {
    renderInHeader()
    const btn = screen.getByRole('button', { name: /Ann Lee/ })
    fireEvent.mouseDown(btn)
    fireEvent.click(btn)
    expect(screen.queryByRole('menu')).toBeNull()
  })
})
