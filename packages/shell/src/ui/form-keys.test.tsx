import React, { useState } from 'react'
import { describe, it, expect, vi, beforeAll } from 'vitest'
import { render, fireEvent, screen } from '@testing-library/react'
import { installFormEnterGuard, usePickerKeys } from './form-keys'
import { Button } from './button'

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
