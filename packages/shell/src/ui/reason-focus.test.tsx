import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { Button } from './button'
import { DocAction } from './detail-header'
import { Input } from './input'
import { PickerList } from './choice'

// ISS-0452 E: a disabled Shell button takes no pointer events, so a title on
// it never shows; disabledReason writes the reason as text (and hover text on
// a wrapper that still gets the pointer).
describe('Button disabledReason', () => {
  it('shows the reason as text and hover text while disabled', () => {
    render(<Button disabled disabledReason="Select a funding bank first.">Execute</Button>)
    const reason = screen.getByText('Select a funding bank first.')
    const button = screen.getByRole('button', { name: 'Execute' })
    expect(button.hasAttribute('disabled')).toBe(true)
    expect(button.getAttribute('aria-describedby')).toBe(reason.id)
    expect(reason.closest('[data-disabled-reason]')?.getAttribute('title')).toBe('Select a funding bank first.')
  })

  it('shows nothing extra when enabled or loading', () => {
    const { container, rerender } = render(<Button disabledReason="Why">Go</Button>)
    expect(container.querySelector('[data-disabled-reason]')).toBeNull()
    rerender(<Button disabled loading disabledReason="Why">Go</Button>)
    expect(container.querySelector('[data-disabled-reason]')).toBeNull()
    expect(screen.queryByText('Why')).toBeNull()
  })

  it('DocAction passes it through', () => {
    render(<DocAction action="submit" disabled disabledReason="Attach at least one receipt.">Submit</DocAction>)
    expect(screen.getByText('Attach at least one receipt.')).toBeTruthy()
  })
})

// ISS-0452 D: a pre-filled default is selected on focus, so typing replaces it.
describe('Input selectOnFocus', () => {
  it('selects the whole value on focus', () => {
    render(<Input aria-label="code" defaultValue="PROJ-2026-001" selectOnFocus />)
    const el = screen.getByLabelText('code') as HTMLInputElement
    fireEvent.focus(el)
    expect(el.selectionStart).toBe(0)
    expect(el.selectionEnd).toBe('PROJ-2026-001'.length)
  })

  it('without it, focus does not select', () => {
    render(<Input aria-label="plain" defaultValue="abc" />)
    const el = screen.getByLabelText('plain') as HTMLInputElement
    el.setSelectionRange(3, 3)
    fireEvent.focus(el)
    expect(el.selectionStart).toBe(3)
  })
})

// ISS-0455 A: the list of a picker outside a DropdownPortal takes the
// usePickerKeys list ref as a prop.
describe('PickerList', () => {
  it('is a listbox and fills the list ref', () => {
    const ref = { current: null as HTMLElement | null }
    render(<PickerList listRef={ref} className="max-h-64"><span>row</span></PickerList>)
    const list = screen.getByRole('listbox')
    expect(ref.current).toBe(list)
    expect(list.className).toContain('max-h-64')
  })
  it('the role can be changed when an outer panel is the listbox', () => {
    const ref = { current: null as HTMLElement | null }
    const { container } = render(<PickerList listRef={ref} role="presentation"><span>row</span></PickerList>)
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(ref.current).toBe(container.firstChild)
  })
})
