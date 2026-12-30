import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { Badge, createStatusBadge } from './badge'
import { Card, cardClass } from './card'
import { Button } from './button'
import { ConfirmDialog, Modal } from './overlay'
import { ClampText, Table, TableScroll, TBody, Td, Th, THead, Tr } from './table'
import { SortTh } from './sortable'
import { FileInput, Select, Switch, Textarea } from './controls'
import { Input } from './input'
import { Amount, Stat } from './data'
import { FormField } from './form-field'

describe('Button', () => {
  it('loading disables it so a double click cannot fire twice', () => {
    const onClick = vi.fn()
    render(<Button loading onClick={onClick}>Save</Button>)
    const btn = screen.getByRole('button', { name: /save/i })
    expect(btn).toBeDisabled()
    fireEvent.click(btn)
    expect(onClick).not.toHaveBeenCalled()
  })
  it('while loading the spinner takes the place of its icon (ISS-0350)', () => {
    const { rerender } = render(<Button icon={<svg data-testid="icon" />}>Save</Button>)
    expect(screen.getByTestId('icon')).toBeInTheDocument()
    rerender(<Button loading icon={<svg data-testid="icon" />}>Save</Button>)
    expect(screen.queryByTestId('icon')).toBeNull()
    expect(screen.getByRole('button', { name: /save/i }).querySelector('.animate-spin')).not.toBeNull()
  })
  it('the press nudge does not touch translate, so a centred button stays put (ISS-0400)', () => {
    render(<Button className="absolute top-1/2 -translate-y-1/2">x</Button>)
    const cls = screen.getByRole('button').className
    expect(cls).toContain('-translate-y-1/2')
    expect(cls).not.toMatch(/active:-?translate-y/)
    expect(cls).toContain('active:[transform:translateY(1px)]')
  })
  it('keeps the HTML default type so existing forms still submit', () => {
    render(<Button>Go</Button>)
    expect(screen.getByRole('button')).not.toHaveAttribute('type')
  })
  it('danger-ghost reads as secondary text, not faint, and turns red on hover (ISS-0307)', () => {
    render(<Button variant="danger-ghost">Void</Button>)
    const cls = screen.getByRole('button', { name: 'Void' }).className
    expect(cls).toContain('text-fg-muted')
    expect(cls).not.toContain('text-fg-faint')
    expect(cls).toContain('hover:text-danger-fg')
  })
})

describe('Badge / createStatusBadge', () => {
  const { StatusBadge, statusLabel } = createStatusBadge({
    approved: { label: 'Approved', tone: 'success' },
    voided: { label: 'Removed', tone: 'dark' },
  })
  it('one table gives the word and the tone', () => {
    const { container } = render(<StatusBadge status="voided" />)
    expect(container.textContent).toBe('Removed')
    expect(statusLabel('approved')).toBe('Approved')
  })
  it('unknown status reads as words, neutral, and warns once in development (ISS-0452)', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const { container } = render(<><StatusBadge status="partially_received" /><StatusBadge status="partially_received" /></>)
    expect(container.textContent).toBe('Partially ReceivedPartially Received')
    expect(container.firstElementChild!.className).toContain('bg-surface-sunken')
    expect(statusLabel('mystery')).toBe('Mystery')
    expect(statusLabel('constructor')).toBe('Constructor')
    expect(warn.mock.calls.filter((c) => String(c[0]).includes('partially_received'))).toHaveLength(1)
    warn.mockRestore()
  })
  it('renders only semantic colour classes', () => {
    const { container } = render(<><Badge variant="danger" dot>x</Badge><Badge variant="warning">y</Badge></>)
    expect(container.innerHTML).not.toMatch(/(?:bg|text)-(?:red|amber|green|neutral|gray)-\d/)
  })
})

describe('Modal', () => {
  it('Escape closes; busy blocks Escape', () => {
    const onClose = vi.fn()
    const { rerender } = render(<Modal open onClose={onClose} title="T">body</Modal>)
    expect(screen.getByRole('dialog')).toHaveAccessibleName('T')
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
    rerender(<Modal open busy onClose={onClose} title="T">body</Modal>)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
  })
  it('renders nothing when closed', () => {
    render(<Modal open={false} onClose={() => {}} title="T">body</Modal>)
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})

describe('ConfirmDialog', () => {
  function Harness({ action }: { action: () => unknown }) {
    const [open, setOpen] = useState(true)
    return open ? <ConfirmDialog title="Void" message="Sure?" confirmLabel="Void" onConfirm={action} onClose={() => setOpen(false)} /> : <p>closed</p>
  }
  it('a failing action keeps the dialog open and shows the error', async () => {
    render(<Harness action={() => Promise.reject({ response: { data: { detail: 'Already paid' } } })} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Void' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Already paid')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })
  it('a successful action closes it', async () => {
    render(<Harness action={() => Promise.resolve()} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Void' })) })
    expect(screen.getByText('closed')).toBeInTheDocument()
  })
})

describe('Table', () => {
  it('locks the header and uses sentence-case header cells', () => {
    const { container } = render(
      <TableScroll><Table><THead><Tr><Th>Number</Th><Th align="right">Amount</Th></Tr></THead>
        <TBody><Tr onClick={() => {}}><Td>PO-1</Td><Td numeric>1.00</Td></Tr></TBody></Table></TableScroll>,
    )
    const thead = container.querySelector('thead')!
    expect(thead.className).toContain('sticky')
    expect(thead.className).toContain('top-0')
    const th = container.querySelectorAll('th')
    expect(th[0].className).not.toContain('uppercase')
    expect(th[1].className).toContain('text-right')
    expect(container.querySelector('tbody tr')!.className).toContain('cursor-pointer')
    expect(container.querySelectorAll('td')[1].className).toContain('tabular-nums')
  })

  it('fit (ISS-0322): tighter cells, one-line headers, actions column pinned on the right', () => {
    const { container } = render(
      <TableScroll scroll="x" bare>
        <Table fit><THead><Tr><SortTh label="Vendor on Receipt" sortKey="v" sort={null} onSort={() => {}} /><Th pin="end">Actions</Th></Tr></THead>
          <TBody><Tr onClick={() => {}}><Td><ClampText>ULINE shipping supply specialists</ClampText></Td><Td pin="end">Open</Td></Tr></TBody></Table>
      </TableScroll>,
    )
    expect(container.firstElementChild!.className).toContain('overflow-x-auto')
    const [sortTh, actionsTh] = Array.from(container.querySelectorAll('th'))
    expect(sortTh.className).toContain('px-3')
    expect(sortTh.className).not.toContain('px-4')
    expect(sortTh.className).toContain('whitespace-nowrap')  // headers stay on one line
    expect(actionsTh.className).toContain('sticky')
    expect(actionsTh.className).toContain('right-0')
    const [cell, pinned] = Array.from(container.querySelectorAll('td'))
    expect(cell.className).toContain('px-3')
    expect(pinned.className).toContain('right-0')
    expect(pinned.className).toContain('bg-surface')
    expect(container.querySelector('tbody tr')!.getAttribute('data-interactive')).toBe('true')
    const clamp = cell.querySelector('span')!
    expect(clamp.className).toContain('line-clamp-2')
    expect(clamp.getAttribute('title')).toBe('ULINE shipping supply specialists')
  })

  it('fit (ISS-0322): the rule beside the pinned column shows only while the table is too wide', () => {
    const RO = globalThis.ResizeObserver
    globalThis.ResizeObserver = class { constructor(private cb: () => void) {} observe() { this.cb() } disconnect() {} } as unknown as typeof ResizeObserver
    const sizes = { scroll: 1200, client: 800 }
    const sw = vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockImplementation(() => sizes.scroll)
    const cw = vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(() => sizes.client)
    try {
      // jsdom has no stylesheet, so the scroll box says overflow-x: auto inline
      const ui = (
        <div style={{ overflowX: 'auto' }}>
          <Table fit><THead><Tr><Th>Vendor</Th><Th pin="end">Actions</Th></Tr></THead>
            <TBody><Tr><Td>ULINE</Td><Td pin="end">Open</Td></Tr></TBody></Table>
        </div>
      )
      const wide = render(ui)
      expect(wide.container.querySelector('table')!.getAttribute('data-overflowing')).toBe('true')
      const th = wide.container.querySelectorAll('th')[1]
      expect(th.className).toContain('[[data-overflowing]_&]:shadow-')   // rule only under data-overflowing
      // the side rule (inset_1px_0) never shows unconditionally; the header's
      // own bottom line does (ISS-0324 point 2)
      expect(th.className).not.toMatch(/(^| )shadow-\[inset_1px_0/)
      expect(th.className).toMatch(/(^| )shadow-\[inset_0_-1px_0_var\(--color-line\)\]/)
      const td = wide.container.querySelectorAll('td')[1]
      expect(td.className).toContain('[[data-overflowing]_&]:shadow-')
      expect(td.className).not.toMatch(/(^| )shadow-/)
      wide.unmount()
      sizes.scroll = 800
      const fits = render(ui)
      expect(fits.container.querySelector('table')!.hasAttribute('data-overflowing')).toBe(false)
    } finally {
      sw.mockRestore(); cw.mockRestore(); globalThis.ResizeObserver = RO
    }
  })

  it('fit is the default (ISS-0447): a plain <Table> gets the tighter fit cells', () => {
    const { container } = render(
      <Table><THead><Tr><SortTh label="Vendor" sortKey="v" sort={null} onSort={() => {}} /><Th>Actions</Th></Tr></THead>
        <TBody><Tr><Td>A</Td><Td>Open</Td></Tr></TBody></Table>,
    )
    expect(container.querySelector('th')!.className).toContain('px-3')
    expect(container.querySelector('td')!.className).toContain('px-3')
    expect(container.querySelector('td')!.className).not.toContain('px-4')
  })

  it('pin="start" (ISS-0447 A5): the first column keeps its width, text wraps in ClampText', () => {
    const { container } = render(
      <Table fit={false}><THead><Tr><Th pin="start" pinWidth={176}>Product</Th><Th pin="start" pinWidth={90} pinLeft={176}>Metric</Th></Tr></THead>
        <TBody><Tr><Td pin="start" pinWidth={176}>S0093 A very long product name from Canada</Td><Td pin="start" pinWidth={90} pinLeft={176}>Demand</Td></Tr></TBody></Table>,
    )
    const [th1, th2] = Array.from(container.querySelectorAll('th'))
    const [td1, td2] = Array.from(container.querySelectorAll('td'))
    for (const c of [th1, td1]) {
      expect(c.className).toContain('sticky')
      expect(c.style.width).toBe('176px')
      expect(c.style.minWidth).toBe('176px')
      expect(c.style.maxWidth).toBe('176px')
      expect(c.style.left).toBe('0px')
    }
    expect(th2.style.left).toBe('176px')
    expect(td2.style.left).toBe('176px')
    const clamp = td1.querySelector('span')!
    expect(clamp.className).toContain('line-clamp-2')
    expect(clamp.className).toContain('wrap-anywhere')
    expect(clamp.title).toBe('S0093 A very long product name from Canada')
    // a cell that is not pinned is untouched
    const plain = render(<Table><TBody><Tr><Td>x</Td></Tr></TBody></Table>).container.querySelector('td')!
    expect(plain.getAttribute('style')).toBeNull()
    expect(plain.className).not.toContain('sticky')
  })

  it('fit={false} nothing changes: nowrap headers, usual padding, no pin', () => {
    const { container } = render(
      <Table fit={false}><THead><Tr><SortTh label="Vendor" sortKey="v" sort={null} onSort={() => {}} /><Th>Actions</Th></Tr></THead>
        <TBody><Tr><Td>A</Td><Td>Open</Td></Tr></TBody></Table>,
    )
    const [sortTh, th] = Array.from(container.querySelectorAll('th'))
    expect(sortTh.className).toContain('whitespace-nowrap')
    expect(sortTh.className).toContain('px-4')
    expect(th.className).not.toContain('sticky')
    expect(container.querySelectorAll('td')[0].className).toContain('px-4')
    expect(container.querySelector('tbody tr')!.hasAttribute('data-interactive')).toBe(false)
  })

  it('every header cell draws its own bottom line, so a coloured header row keeps it (ISS-0337)', () => {
    const line = /(^| )shadow-\[inset_0_-1px_0_var\(--color-line\)\]/
    const { container } = render(
      <Table fit><THead><Tr className="bg-surface-subtle">
        <SortTh label="Vendor" sortKey="v" sort={null} onSort={() => {}} />
        <Th align="right">Amount</Th>
        <Th className="border-b-2 border-line-strong">Own border</Th>
        <Th pin="end">Actions</Th>
      </Tr></THead><TBody><Tr><Td>A</Td><Td>1</Td><Td>x</Td><Td pin="end">Open</Td></Tr></TBody></Table>,
    )
    const [sortTh, th, own, pinned] = Array.from(container.querySelectorAll('th'))
    expect(sortTh.className).toMatch(line)
    expect(th.className).toMatch(line)
    expect(pinned.className).toMatch(line)           // same line as the others, no extra one
    expect(own.className).not.toMatch(line)          // its own border only: no double line
    expect(container.querySelector('td')!.className).not.toMatch(/(^| )shadow-/)
  })
})

describe('Select', () => {
  it('className sizes the wrapper; the select stays full width', () => {
    const { container } = render(<Select className="w-40" defaultValue="a"><option value="a">A</option></Select>)
    expect(container.firstElementChild!.className).toContain('w-40')
    expect(container.querySelector('select')!.className).toContain('w-full')
  })
  it('without a width it is content-sized like a native select, not full width', () => {
    const { container } = render(<Select defaultValue="a"><option value="a">A</option></Select>)
    const wrap = container.firstElementChild!.className
    expect(wrap).toContain('inline-block')
    expect(wrap).not.toMatch(/(^|\s)w-full(\s|$)/)
  })
  it('is never narrower than 10rem, whatever the page class; narrow drops that (ISS-0447 C2)', () => {
    const { container } = render(<Select className="w-28" defaultValue="a"><option value="a">Bank Transfer</option></Select>)
    expect((container.firstElementChild as HTMLElement).style.minWidth).toBe('10rem')
    const n = render(<Select narrow className="w-24" defaultValue="a"><option value="a">25</option></Select>).container
    expect((n.firstElementChild as HTMLElement).style.minWidth).toBe('')
    expect(n.querySelector('select')!.hasAttribute('narrow')).toBe(false)
  })
})

describe('Input date / month / time least width (ISS-0447 A2)', () => {
  it('a month field is at least 10.5rem even with w-36 (December 2026 fits)', () => {
    const { container } = render(<Input type="month" className="w-36" aria-label="m" />)
    expect(container.querySelector('input')!.style.minWidth).toBe('10.5rem')
  })
  it('date and time fields have their own least width; a page style cannot lower it', () => {
    const d = render(<Input type="date" style={{ minWidth: 20 }} aria-label="d" />).container.querySelector('input')!
    expect(d.style.minWidth).toBe('9rem')
    const t = render(<Input type="time" aria-label="t" />).container.querySelector('input')!
    expect(t.style.minWidth).toBe('7.5rem')
  })
  it('text fields and bare inputs are left alone', () => {
    expect(render(<Input aria-label="x" className="w-20" />).container.querySelector('input')!.getAttribute('style')).toBeNull()
    expect(render(<Input bare type="date" aria-label="y" />).container.querySelector('input')!.getAttribute('style')).toBeNull()
  })
})

describe('Modal dismissible=false', () => {
  it('has no close button and ignores Escape', () => {
    const onClose = vi.fn()
    render(<Modal open dismissible={false} onClose={onClose} title="Change password">x</Modal>)
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).not.toHaveBeenCalled()
  })
})

describe('Modal closing rules', () => {
  it('does not close on a backdrop click by default', () => {
    const onClose = vi.fn()
    render(<Modal open onClose={onClose} title="Reject">x</Modal>)
    const backdrop = screen.getByRole('dialog').parentElement!
    fireEvent.mouseDown(backdrop)
    expect(onClose).not.toHaveBeenCalled()
  })
  it('closeOnEscape={false} keeps it open on Escape', () => {
    const onClose = vi.fn()
    render(<Modal open closeOnEscape={false} onClose={onClose} title="Reject">x</Modal>)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).not.toHaveBeenCalled()
  })
})

describe('DropdownPortal inside a Modal', () => {
  it('a click elsewhere in the dialog closes the dropdown', async () => {
    const { DropdownPortal } = await import('./popover')
    const onClose = vi.fn()
    render(
      <Modal open onClose={() => {}} title="Upload">
        <p>field</p>
        <DropdownPortal anchorRect={new DOMRect(10, 10, 100, 20)} onClose={onClose}>
          <button type="button">Vendor A</button>
        </DropdownPortal>
      </Modal>,
    )
    const layer = screen.getByTestId('dropdown-dismiss')
    const dialogRoot = screen.getByRole('dialog').parentElement!
    const z = (el: Element) => Number(/\bz-(?:\[)?(\d+)/.exec(el.className)?.[1] ?? 0)
    // mounted together, the child portal lands before the dialog in the DOM,
    // so only a higher z-index keeps the dismiss layer above it
    expect(z(layer)).toBeGreaterThan(z(dialogRoot))
    fireEvent.click(layer)
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})

describe('Switch', () => {
  it('reports the next value, is type=button and respects disabled', () => {
    const seen: boolean[] = []
    const { rerender } = render(<form onSubmit={() => seen.push(true)}><Switch checked={false} onCheckedChange={(v) => seen.push(v)} aria-label="TLS" /></form>)
    const sw = screen.getByRole('switch', { name: 'TLS' })
    expect(sw).toHaveAttribute('type', 'button')
    expect(sw).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(sw)
    expect(seen).toEqual([true])
    rerender(<form><Switch checked onCheckedChange={(v) => seen.push(v)} aria-label="TLS" disabled /></form>)
    fireEvent.click(screen.getByRole('switch', { name: 'TLS' }))
    expect(seen).toEqual([true])
  })
})

describe('Modal stacked', () => {
  it('a stacked modal sits one layer above a normal one, below dropdowns', () => {
    render(<>
      <Modal open onClose={() => {}} title="Parent">p</Modal>
      <Modal open stacked onClose={() => {}} title="Child">c</Modal>
    </>)
    const layer = (name: string) => screen.getByRole('dialog', { name }).parentElement!
    expect(layer('Parent').className).toContain('z-50')
    expect(layer('Child').className).toContain('z-[55]')
  })
})

describe('control state', () => {
  it('warning draws the warning frame; error wins over warning and sets aria-invalid', () => {
    render(<>
      <Input aria-label="w" warning />
      <Input aria-label="e" warning error />
      <Textarea aria-label="t" warning />
      <Select aria-label="s" warning><option>a</option></Select>
    </>)
    const w = screen.getByLabelText('w')
    expect(w.className).toContain('border-warning-line')
    expect(w).not.toHaveAttribute('aria-invalid')
    const e = screen.getByLabelText('e')
    expect(e.className).toContain('border-danger-solid')
    expect(e.className).not.toContain('border-warning-line')
    expect(e).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByLabelText('t').className).toContain('border-warning-line')
    // The themed Select (ISS-0432): the visible button carries the frame.
    expect(screen.getByRole('button', { name: 's' }).className).toContain('border-warning-line')
  })
})

describe('Badge size / category / passthrough', () => {
  it('sm is the dense size, catN uses the category tokens, span props pass through', () => {
    render(<>
      <Badge size="sm" variant="cat4" data-testid="b" aria-label="Prepayment" dot>Prepayment</Badge>
      <Badge data-testid="m">Regular</Badge>
    </>)
    const b = screen.getByTestId('b')
    expect(b.className).toContain('text-2xs')
    expect(b.className).toContain('bg-cat4-soft')
    expect(b).toHaveAttribute('aria-label', 'Prepayment')
    expect(b.firstElementChild?.className).toContain('bg-cat4-fg')
    render(<Badge variant="solid" data-testid="s">Required</Badge>)
    const solid = screen.getByTestId('s').className.split(' ')
    expect(solid).toContain('bg-accent-fill') // the filled accent (ISS-0278)
    expect(solid).not.toContain('bg-accent-soft')
    const m = screen.getByTestId('m')
    expect(m.className).toContain('text-xs')
    expect(m.className).not.toContain('text-2xs')
  })
})

describe('StatusBadge size / dot', () => {
  const { StatusBadge } = createStatusBadge({ paid: { label: 'Paid', tone: 'dark' } })
  it('keeps the dot by default; dot={false} drops it; size="sm" is the dense size', () => {
    render(<>
      <StatusBadge status="paid" />
      <StatusBadge status="paid" label="Paid (sm)" size="sm" dot={false} />
    </>)
    const plain = screen.getByText('Paid')
    expect(plain.querySelector('[aria-hidden]')).not.toBeNull()
    expect(plain.className).toContain('text-xs')
    const sm = screen.getByText('Paid (sm)')
    expect(sm.querySelector('[aria-hidden]')).toBeNull()
    expect(sm.className).toContain('text-2xs')
  })
})

describe('Card', () => {
  it('raised by default; inset is flat with the smaller radius; as + props pass through', () => {
    render(<>
      <Card data-testid="c">x</Card>
      <Card inset as="section" aria-label="box" data-testid="i">y</Card>
    </>)
    const c = screen.getByTestId('c').className.split(' ')
    expect(c).toContain('rounded-xl'); expect(c).toContain('shadow-xs')
    const i = screen.getByTestId('i')
    expect(i.tagName).toBe('SECTION')
    expect(i).toHaveAttribute('aria-label', 'box')
    expect(i.className.split(' ')).toContain('rounded-lg')
    expect(i.className).not.toContain('shadow')
  })
  it('cardClass is exactly the Card frame', () => {
    render(<><Card data-testid="a">a</Card><Card inset data-testid="b">b</Card></>)
    expect(screen.getByTestId('a').className).toBe(cardClass())
    expect(screen.getByTestId('b').className).toBe(cardClass({ inset: true }))
  })
  it('ref reaches the rendered element', () => {
    let el: HTMLElement | null = null
    render(<Card ref={(n) => { el = n }} as="aside">z</Card>)
    expect(el).not.toBeNull()
    expect((el as unknown as HTMLElement).tagName).toBe('ASIDE')
  })
})

describe('Amount', () => {
  it('with a currency follows the money rule: symbol before the number (ISS-0307)', () => {
    const { container } = render(<><Amount value={1234} currency="CAD" /><Amount value={-5} currency="USD" /><Amount value={7} currency="JPY" /></>)
    const texts = Array.from(container.querySelectorAll('span')).map((s) => s.textContent)
    expect(texts).toEqual(['CA$1,234.00', '-US$5.00', 'JPY 7.00'])
  })
  it('without a currency stays a bare figure; no amount is "—"', () => {
    const { container } = render(<><Amount value="80" /><Amount value={null} currency="CAD" /></>)
    expect(Array.from(container.querySelectorAll('span')).map((s) => s.textContent)).toEqual(['80.00', '—'])
  })
})

describe('FileInput (ISS-0323)', () => {
  it('is full width when shown', () => {
    render(<FileInput data-testid="f" />)
    const cls = screen.getByTestId('f').className.split(/\s+/)
    expect(cls).toContain('block')
    expect(cls).toContain('w-full')
  })
  it('takes no width when the page hides it with sr-only or hidden', () => {
    render(<><FileInput data-testid="a" className="sr-only" /><FileInput data-testid="b" className="hidden" /></>)
    for (const id of ['a', 'b']) {
      const cls = screen.getByTestId(id).className.split(/\s+/)
      expect(cls).not.toContain('w-full')
      expect(cls).not.toContain('block')
    }
    expect(screen.getByTestId('a').className.split(/\s+/)).toContain('sr-only')
    expect(screen.getByTestId('b').className.split(/\s+/)).toContain('hidden')
  })
})

describe('FormField', () => {
  it('points its label at a single Shell field without htmlFor (ISS-0350)', () => {
    render(<FormField label="Vendor name"><Input /></FormField>)
    expect(screen.getByLabelText('Vendor name').tagName).toBe('INPUT')
    render(<FormField label="Notes"><Textarea /></FormField>)
    expect(screen.getByLabelText('Notes').tagName).toBe('TEXTAREA')
  })

  it('keeps the id the page gave and leaves other children alone', () => {
    render(<FormField label="Code"><Input id="code-x" /></FormField>)
    expect(screen.getByLabelText('Code').id).toBe('code-x')
    const { container } = render(<FormField label="Pick"><div data-testid="picker">x</div></FormField>)
    expect(container.querySelector('label')?.getAttribute('for')).toBeNull()
    expect(screen.getByTestId('picker').id).toBe('')
  })
})

describe('Stat (ISS-0350)', () => {
  it('a clickable stat shows the arrow; a plain one does not', () => {
    const { container, rerender } = render(<Stat label="On site" value={3} onClick={() => {}} />)
    expect(container.querySelector('button svg.lucide-arrow-right')).not.toBeNull()
    rerender(<Stat label="On site" value={3} />)
    expect(container.querySelector('svg.lucide-arrow-right')).toBeNull()
  })
  it('a link-wrapped stat can ask for the arrow, and the label is 14px', () => {
    const { container } = render(<Stat label="Expected" value={5} arrow icon={<i data-testid="ic" />} />)
    expect(container.querySelector('svg.lucide-arrow-right')).not.toBeNull()
    expect(screen.getByTestId('ic')).toBeTruthy()
    expect(screen.getByText('Expected').className).toContain('text-sm')
  })
  it('tone colours the value; small size uses small text', () => {
    render(<Stat label="Diff" value="-1.00" tone="bad" size="sm" />)
    const v = screen.getByText('-1.00')
    expect(v.className).toContain('text-danger-fg')
    expect(v.className).toContain('text-sm')
  })
  it('loading shows a grey bar, never the figure (ISS-0455 C1)', () => {
    const { rerender } = render(<Stat label="Unmatched" value={0} loading />)
    expect(screen.queryByText('0')).toBeNull()
    expect(screen.getByRole('status', { name: 'Loading' })).toBeTruthy()
    rerender(<Stat label="Unmatched" value={0} />)
    expect(screen.getByText('0')).toBeTruthy()
  })
})
