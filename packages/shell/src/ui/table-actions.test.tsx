import { act, render } from '@testing-library/react'
import { Table, TableActions, TBody, Td, Th, THead, Tr } from './table'

/** jsdom has no layout: the scroll box reports the widths given here. `wide` is
 *  the width the table needs with its buttons side by side, `stacked` the width
 *  it needs once they are stacked (narrower). */
function withLayout(sizes: { wide: number; stacked: number; client: number }, run: (again: () => void) => void) {
  const RO = globalThis.ResizeObserver
  const callbacks: Array<() => void> = []
  globalThis.ResizeObserver = class {
    constructor(private cb: () => void) { callbacks.push(cb) }
    observe() { this.cb() }
    disconnect() {}
  } as unknown as typeof ResizeObserver
  const sw = vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockImplementation(function (this: HTMLElement) {
    const table = this.querySelector('table')
    return table?.hasAttribute('data-overflowing') ? sizes.stacked : sizes.wide
  })
  const cw = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => sizes.client)
  try {
    run(() => act(() => { callbacks.forEach((cb) => cb()) }))
  } finally {
    sw.mockRestore(); cw.mockRestore(); globalThis.ResizeObserver = RO
  }
}

const ui = (
  // jsdom has no stylesheet, so the scroll box says overflow-x: auto inline
  <div style={{ overflowX: 'auto' }}>
    <Table fit>
      <THead><Tr><Th>Vendor</Th><Th pin="end">Action</Th></Tr></THead>
      <TBody><Tr><Td>ULINE</Td><Td pin="end">
        <TableActions><button>Match Invoice</button><button>Assign</button><button>Remove</button></TableActions>
      </Td></Tr></TBody>
    </Table>
  </div>
)

describe('TableActions', () => {
  it('buttons sit side by side, and stack only while the table is too wide', () => {
    const { container } = render(<TableActions align="end"><button>A</button><button>B</button></TableActions>)
    const cls = (container.firstElementChild as HTMLElement).className
    expect(cls).toContain('flex items-center')
    expect(cls).toContain('justify-end')
    expect(cls).not.toMatch(/(^| )flex-col/)                 // not stacked by itself
    expect(cls).toContain('[[data-overflowing]_&]:flex-col')  // stacked only under data-overflowing
  })

  it('a window too narrow for the side-by-side buttons stays stacked, even though the stacked table would fit', () => {
    withLayout({ wide: 1200, stacked: 900, client: 1000 }, (again) => {
      const { container } = render(ui)
      const table = container.querySelector('table')!
      expect(table.getAttribute('data-overflowing')).toBe('true')
      again(); again()                                         // later resize checks: no flip back
      expect(table.getAttribute('data-overflowing')).toBe('true')
    })
  })

  it('a window wide enough for the side-by-side buttons does not stack', () => {
    withLayout({ wide: 950, stacked: 800, client: 1000 }, (again) => {
      const { container } = render(ui)
      const table = container.querySelector('table')!
      expect(table.hasAttribute('data-overflowing')).toBe(false)
      again()
      expect(table.hasAttribute('data-overflowing')).toBe(false)
    })
  })
})
