import { describe, it, expect } from 'vitest'
import { fireEvent, render } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { TabStoreProvider } from './TabStoreContext'
import { TabBar } from './TabBar'

// ISS-0306 point 4: the bar hides its scrollbar, so a mouse wheel scrolls it
// sideways and the active tab is kept in view.
function setup() {
  const tabs = Array.from({ length: 8 }, (_, i) => ({
    key: `/t${i}`, title: `Tab ${i}`, kind: 'page' as const, path: `/t${i}`, pinned: false, closable: true,
  }))
  const { container } = render(
    <TabStoreProvider options={{ initialTabs: tabs }}>
      <MemoryRouter initialEntries={['/t0']}>
        <TabBar />
      </MemoryRouter>
    </TabStoreProvider>,
  )
  const bar = container.firstElementChild as HTMLDivElement
  // jsdom has no layout: give the bar a sideways overflow.
  let left = 0
  Object.defineProperty(bar, 'scrollWidth', { configurable: true, value: 1000 })
  Object.defineProperty(bar, 'clientWidth', { configurable: true, value: 300 })
  Object.defineProperty(bar, 'scrollLeft', { configurable: true, get: () => left, set: (v: number) => { left = v } })
  return bar
}

describe('TabBar', () => {
  it('hides the scrollbar but still scrolls sideways', () => {
    const bar = setup()
    expect(bar.className).toContain('overflow-x-auto')
    expect(bar.className).toContain('[scrollbar-width:none]')
    expect(bar.className).toContain('[&::-webkit-scrollbar]:hidden')
  })

  it('turns a vertical wheel turn into a sideways scroll', () => {
    const bar = setup()
    const notCancelled = fireEvent.wheel(bar, { deltaY: 120 })
    expect(bar.scrollLeft).toBe(120)
    expect(notCancelled).toBe(false) // the page itself does not scroll as well
  })

  it('leaves a sideways (trackpad) or zoom wheel to the browser', () => {
    const bar = setup()
    expect(fireEvent.wheel(bar, { deltaX: 40, deltaY: 5 })).toBe(true)
    expect(fireEvent.wheel(bar, { deltaY: 100, ctrlKey: true })).toBe(true)
    expect(bar.scrollLeft).toBe(0)
  })

  it('does nothing when every tab fits', () => {
    const bar = setup()
    Object.defineProperty(bar, 'scrollWidth', { configurable: true, value: 300 })
    expect(fireEvent.wheel(bar, { deltaY: 100 })).toBe(true)
    expect(bar.scrollLeft).toBe(0)
  })

  it('marks only the active tab, which is what is scrolled into view', () => {
    const bar = setup()
    const marked = bar.querySelectorAll('[data-tab-active]')
    expect(marked).toHaveLength(1)
    expect(marked[0].textContent).toContain('Tab 0')
  })
})
