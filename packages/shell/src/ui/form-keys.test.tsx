import React, { useState } from 'react'
import { describe, it, expect, vi, beforeAll } from 'vitest'
import { render, fireEvent, screen } from '@testing-library/react'
import { installFormEnterGuard, scrollActiveIntoView, usePickerKeys } from './form-keys'
import { Button } from './button'
import { MenuItem } from './choice'

// jsdom does not perform implicit submission, so the guard is checked the way
// the browser decides: a keydown whose default was prevented does not submit.
function pressEnter(el: Element): boolean {
  const ev = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })
  el.dispatchEvent(ev)
  return ev.defaultPrevented
}

describe('Enter in forms (ISS-0336)', () => {
  beforeAll(() => installFormEnterGuard(document))

  it('blocks Enter in a one-line field of a document form (Cancel first, like New PR)', () => {
    render(
      <form>
        <input aria-label="Title" />
        <input aria-label="Date" type="date" />
        <input aria-label="Agree" type="checkbox" />
        <Button>Cancel</Button>
        <Button type="submit">Submit for Approval</Button>
      </form>,
    )
    expect(pressEnter(screen.getByLabelText('Title'))).toBe(true)
    expect(pressEnter(screen.getByLabelText('Date'))).toBe(true)
    expect(pressEnter(screen.getByLabelText('Agree'))).toBe(true)
  })

  it('leaves textareas, buttons and fields outside a form alone', () => {
    render(
      <div>
        <form>
          <textarea aria-label="Notes" />
          <Button type="submit">Save</Button>
        </form>
        <input aria-label="Loose" />
      </div>,
    )
    expect(pressEnter(screen.getByLabelText('Notes'))).toBe(false)
    expect(pressEnter(screen.getByText('Save'))).toBe(false)
    expect(pressEnter(screen.getByLabelText('Loose'))).toBe(false)
  })

  it('keeps Enter-submits for search forms and forms that ask for it', () => {
    render(
      <div>
        <form role="search"><input aria-label="Search" /></form>
        <form data-enter-submits><input aria-label="Email" /></form>
      </div>,
    )
    expect(pressEnter(screen.getByLabelText('Search'))).toBe(false)
    expect(pressEnter(screen.getByLabelText('Email'))).toBe(false)
  })

  it('still blocks when the field stops the event itself', () => {
    render(
      <form>
        <input aria-label="Stopper" onKeyDown={(e) => e.stopPropagation()} />
        <Button type="submit">Save</Button>
      </form>,
    )
    expect(pressEnter(screen.getByLabelText('Stopper'))).toBe(true)
  })
})

function Picker({ items, onPick, onClose, arrowsFirst }: {
  items: string[]; onPick: (s: string) => void; onClose?: () => void; arrowsFirst?: boolean
}) {
  const [q, setQ] = useState('')
  const keys = usePickerKeys(items, onPick, { open: true, onClose, arrowsFirst })
  return (
    <form>
      <input aria-label="Find" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={keys.onKeyDown} />
      {items.map((s, i) => <span key={s} data-active={i === keys.active || undefined}>{s}</span>)}
    </form>
  )
}

describe('usePickerKeys', () => {
  it('Enter picks the first match; arrows move the highlight', () => {
    const onPick = vi.fn()
    render(<Picker items={['Ann', 'Bob', 'Cy']} onPick={onPick} />)
    const input = screen.getByLabelText('Find')
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).toHaveBeenLastCalledWith('Ann')
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(screen.getByText('Cy').getAttribute('data-active')).toBe('true')
    fireEvent.keyDown(input, { key: 'ArrowUp' })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).toHaveBeenLastCalledWith('Bob')
  })

  it('with no matches, Enter picks nothing', () => {
    const onPick = vi.fn()
    render(<Picker items={[]} onPick={onPick} />)
    fireEvent.keyDown(screen.getByLabelText('Find'), { key: 'Enter' })
    expect(onPick).not.toHaveBeenCalled()
  })

  it('arrowsFirst: Enter alone closes the list and keeps the text; after an arrow it picks', () => {
    const onPick = vi.fn()
    const onClose = vi.fn()
    render(<Picker items={['Princess Auto', 'Canadian Tire']} onPick={onPick} onClose={onClose} arrowsFirst />)
    const input = screen.getByLabelText('Find')
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).not.toHaveBeenCalled()
    expect(onClose).toHaveBeenCalledTimes(1)
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).toHaveBeenLastCalledWith('Princess Auto')
  })

  it('a new match list starts from the top again', () => {
    const onPick = vi.fn()
    const { rerender } = render(<Picker items={['Ann', 'Bob']} onPick={onPick} />)
    const input = screen.getByLabelText('Find')
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    rerender(<Picker items={['Dee', 'Eve', 'Fay']} onPick={onPick} />)
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).toHaveBeenLastCalledWith('Dee')
  })
})

/** A picker that opens and closes like the real ones (UserCombobox, PR vendor). */
function OpenPicker({ items, onPick = () => {}, arrowsFirst }: { items: string[]; onPick?: (s: string) => void; arrowsFirst?: boolean }) {
  const [open, setOpen] = useState(false)
  const keys = usePickerKeys(items, (s) => { onPick(s); setOpen(false) }, {
    open, arrowsFirst, onOpen: () => setOpen(true), onClose: () => setOpen(false),
  })
  return (
    <form>
      <input aria-label="Find" onFocus={() => setOpen(true)} onClick={keys.onClick} onKeyDown={keys.onKeyDown} />
      {open && (
        <div data-testid="list" ref={keys.listRef as React.RefObject<HTMLDivElement>}>
          {items.map((s, i) => <MenuItem key={s} active={i === keys.active}>{s}</MenuItem>)}
        </div>
      )}
    </form>
  )
}

describe('usePickerKeys: open again and keep the highlight in view (08/12)', () => {
  it('a click in the field opens the list again after Escape or Enter closed it', () => {
    const onPick = vi.fn()
    render(<OpenPicker items={['Ann', 'Bob']} onPick={onPick} />)
    const input = screen.getByLabelText('Find')
    fireEvent.focus(input)
    expect(screen.getByTestId('list')).toBeInTheDocument()
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByTestId('list')).not.toBeInTheDocument()
    fireEvent.click(input)
    expect(screen.getByTestId('list')).toBeInTheDocument()
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).toHaveBeenLastCalledWith('Ann')
    expect(screen.queryByTestId('list')).not.toBeInTheDocument()
    fireEvent.click(input)
    expect(screen.getByTestId('list')).toBeInTheDocument()
  })

  it('ArrowDown opens a closed list; a click on an open list changes nothing', () => {
    render(<OpenPicker items={['Ann', 'Bob']} />)
    const input = screen.getByLabelText('Find')
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(screen.getByTestId('list')).toBeInTheDocument()
    expect(screen.getByText('Ann').getAttribute('data-active')).toBe('true')
    fireEvent.click(input)
    expect(screen.getByTestId('list')).toBeInTheDocument()
    expect(screen.getByText('Ann').getAttribute('data-active')).toBe('true')
  })

  it('opened again, the old highlight is gone: Enter alone picks nothing (arrowsFirst)', () => {
    const onPick = vi.fn()
    render(<OpenPicker items={['Ann', 'Bob']} onPick={onPick} arrowsFirst />)
    const input = screen.getByLabelText('Find')
    fireEvent.focus(input)
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'Escape' })
    fireEvent.click(input)
    expect(screen.getByTestId('list')).toBeInTheDocument()
    expect(screen.getByText('Bob').getAttribute('data-active')).toBeNull()
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onPick).not.toHaveBeenCalled()
    expect(screen.queryByTestId('list')).not.toBeInTheDocument()
  })

  it('without onOpen nothing changes: a click and ArrowDown on a closed list do nothing', () => {
    function Plain() {
      const keys = usePickerKeys(['Ann'], () => {}, { open: false })
      return <input aria-label="Find" onClick={keys.onClick} onKeyDown={keys.onKeyDown} />
    }
    render(<Plain />)
    const input = screen.getByLabelText('Find')
    fireEvent.click(input)
    expect(fireEvent.keyDown(input, { key: 'ArrowDown' })).toBe(true)
  })

  it('scrollActiveIntoView scrolls only the list box, by just enough', () => {
    const list = document.createElement('div')
    const row = document.createElement('div')
    row.setAttribute('data-active', 'true')
    list.appendChild(row)
    list.getBoundingClientRect = () => ({ top: 100, bottom: 300 }) as DOMRect
    row.getBoundingClientRect = () => ({ top: 290, bottom: 326 }) as DOMRect
    scrollActiveIntoView(list)
    expect(list.scrollTop).toBe(26)
    list.scrollTop = 50
    row.getBoundingClientRect = () => ({ top: 80, bottom: 116 }) as DOMRect
    scrollActiveIntoView(list)
    expect(list.scrollTop).toBe(30)
    row.getBoundingClientRect = () => ({ top: 150, bottom: 186 }) as DOMRect
    scrollActiveIntoView(list)
    expect(list.scrollTop).toBe(30)
    expect(() => scrollActiveIntoView(null)).not.toThrow()
  })

  it('arrows scroll the list; opening the list does not', () => {
    const spy = vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    // Every row sits below the list box, so any scroll call would move it.
    spy.mockImplementation(function (this: HTMLElement) {
      return (this.dataset.testid === 'list' ? { top: 0, bottom: 100 } : { top: 200, bottom: 236 }) as DOMRect
    })
    render(<OpenPicker items={['Ann', 'Bob', 'Cy']} />)
    const input = screen.getByLabelText('Find')
    fireEvent.focus(input)
    const list = screen.getByTestId('list')
    expect(list.scrollTop).toBe(0)
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(screen.getByText('Bob').getAttribute('data-active')).toBe('true')
    expect(list.scrollTop).toBe(136)
    spy.mockRestore()
  })
})
