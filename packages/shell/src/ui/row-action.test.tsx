import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { RowAction } from './row-action'

describe('RowAction (ISS-0441)', () => {
  it('draws the icon of the action before the text and is never a submit button', () => {
    const onClick = vi.fn()
    render(<RowAction action="view" onClick={onClick}>View</RowAction>)
    const b = screen.getByRole('button', { name: 'View' })
    expect(b.getAttribute('type')).toBe('button')
    expect(b.firstElementChild?.tagName.toLowerCase()).toBe('svg')
    fireEvent.click(b)
    expect(onClick).toHaveBeenCalledTimes(1)
  })

  it('Reject is always red, Void only under the mouse, Approve is a normal action', () => {
    render(<><RowAction action="reject">Reject</RowAction><RowAction action="void">Void</RowAction><RowAction action="approve">Approve</RowAction></>)
    const cls = (n: string) => screen.getByRole('button', { name: n }).className
    expect(cls('Reject').split(' ')).toContain('text-danger-fg')
    expect(cls('Void').split(' ')).not.toContain('text-danger-fg')
    expect(cls('Void')).toContain('hover:text-danger-fg')
    expect(cls('Approve')).toContain('text-accent-fg')
    for (const n of ['Reject', 'Void', 'Approve']) expect(cls(n).split(' ')).not.toContain('border')
  })

  it('can be a link, and is off while loading', () => {
    render(<><RowAction as="a" action="open" href="/x">Open</RowAction><RowAction action="refresh" loading>Resend</RowAction></>)
    expect(screen.getByRole('link', { name: 'Open' }).getAttribute('href')).toBe('/x')
    expect((screen.getByRole('button', { name: 'Resend' }) as HTMLButtonElement).disabled).toBe(true)
  })
})
