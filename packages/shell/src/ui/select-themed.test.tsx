import React, { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { Select, SelectLookProvider } from './controls'
import { Modal } from './overlay'
import { Pagination } from './Pagination'

function Controlled({ options = ['Apple', 'Banana', 'Cherry'], onChange }: { options?: string[]; onChange?: (v: string) => void }) {
  const [v, setV] = useState('Banana')
  return (
    <SelectLookProvider look="themed">
      <label htmlFor="fruit">Fruit</label>
      <Select id="fruit" name="fruit" value={v} onChange={(e) => { setV(e.target.value); onChange?.(e.target.value) }}>
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </Select>
    </SelectLookProvider>
  )
}

const trigger = () => screen.getByRole('button', { name: 'Fruit' })

describe('ISS-0432 themed Select', () => {
  it('without a provider (every app) opens the themed list', () => {
    render(<Select aria-label="Plain"><option>One</option></Select>)
    expect(screen.getByRole('button', { name: 'Plain' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it('look="native" keeps the browser\'s own select', () => {
    render(<SelectLookProvider look="native"><Select aria-label="Plain"><option>One</option></Select></SelectLookProvider>)
    expect(screen.getByRole('combobox', { name: 'Plain' })).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('shows the chosen option and keeps the hidden select for the form', () => {
    const { container } = render(<Controlled />)
    expect(trigger()).toHaveTextContent('Banana')
    expect(trigger()).toHaveAttribute('type', 'button')
    const sel = container.querySelector('select')!
    expect(sel).toHaveAttribute('name', 'fruit')
    expect(sel.value).toBe('Banana')
  })

  it('a click opens the themed list with a tick on the chosen option; a pick fires onChange', () => {
    const onChange = vi.fn()
    const { container } = render(<Controlled onChange={onChange} />)
    fireEvent.click(trigger())
    const list = screen.getByRole('listbox')
    expect(list).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Banana' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByPlaceholderText('Search…')).toBeNull()   // 3 options: no search box
    fireEvent.click(screen.getByRole('option', { name: 'Cherry' }))
    expect(onChange).toHaveBeenCalledWith('Cherry')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(trigger()).toHaveTextContent('Cherry')
    expect(container.querySelector('select')!.value).toBe('Cherry')
  })

  it('keyboard: ArrowDown opens, arrows move, Enter picks; Escape only closes', () => {
    const onChange = vi.fn()
    render(<Controlled onChange={onChange} />)
    fireEvent.keyDown(trigger(), { key: 'ArrowDown' })
    expect(screen.getByRole('listbox')).toBeInTheDocument()
    fireEvent.keyDown(trigger(), { key: 'ArrowDown' })   // Banana -> Cherry
    fireEvent.keyDown(trigger(), { key: 'Enter' })
    expect(onChange).toHaveBeenCalledWith('Cherry')
    fireEvent.keyDown(trigger(), { key: 'Enter' })
    fireEvent.keyDown(trigger(), { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(onChange).toHaveBeenCalledTimes(1)
  })

  it('more than 10 options: a search box filters, and says No matches', () => {
    const many = Array.from({ length: 12 }, (_, i) => `Vendor ${String(i + 1).padStart(2, '0')}`).concat('Banana')
    render(<Controlled options={many} />)
    fireEvent.click(trigger())
    const search = screen.getByPlaceholderText('Search…')
    fireEvent.change(search, { target: { value: 'dor 1' } })
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['Vendor 10', 'Vendor 11', 'Vendor 12'])
    fireEvent.change(search, { target: { value: 'zzz' } })
    expect(screen.getByText('No matches')).toBeInTheDocument()
  })

  it('disabled options cannot be picked; group headings show', () => {
    const onChange = vi.fn()
    render(
      <SelectLookProvider look="themed">
        <Select aria-label="Kind" defaultValue="a" onChange={(e) => onChange(e.target.value)}>
          <optgroup label="Fruit">
            <option value="a">Apple</option>
            <option value="b" disabled>Blocked</option>
          </optgroup>
        </Select>
      </SelectLookProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Kind' }))
    expect(screen.getByText('Fruit')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('option', { name: 'Blocked' }))
    expect(onChange).not.toHaveBeenCalled()
  })

  it('a disabled Select does not open', () => {
    render(
      <SelectLookProvider look="themed">
        <Select aria-label="Locked" disabled><option>One</option></Select>
      </SelectLookProvider>,
    )
    const b = screen.getByRole('button', { name: 'Locked' })
    expect(b).toBeDisabled()
    fireEvent.click(b)
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('Escape in the list does not close the dialog it sits in', () => {
    const onClose = vi.fn()
    render(
      <SelectLookProvider look="themed">
        <Modal open onClose={onClose} title="Edit">
          <Select aria-label="In dialog" defaultValue="x"><option value="x">X</option><option value="y">Y</option></Select>
        </Modal>
      </SelectLookProvider>,
    )
    const b = screen.getByRole('button', { name: 'In dialog' })
    fireEvent.click(b)
    fireEvent.keyDown(b, { key: 'Escape' })
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(onClose).not.toHaveBeenCalled()
  })

  it('the search box is marked so typing in it does not make the tab unsaved', () => {
    const many = Array.from({ length: 12 }, (_, i) => `Option ${i + 1}`)
    render(<Controlled options={['Banana', ...many]} />)
    fireEvent.click(trigger())
    expect(screen.getByRole('textbox', { name: 'Search options' })).toHaveAttribute('data-unsaved-ignore')
  })

  it('letters typed on the button while the list opens go into the search', () => {
    const many = Array.from({ length: 12 }, (_, i) => `Option ${i + 1}`)
    render(<Controlled options={['Banana', ...many]} />)
    fireEvent.click(trigger())
    fireEvent.keyDown(trigger(), { key: '1' })
    fireEvent.keyDown(trigger(), { key: '2' })
    expect(screen.getByRole('textbox', { name: 'Search options' })).toHaveValue('12')
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['Option 12'])
  })

  it('the table pager Per page is the themed list too, and a pick resets to page 1', () => {
    const onSize = vi.fn()
    const onPage = vi.fn()
    render(<Pagination page={3} pageSize={20} total={200} onPageChange={onPage} onPageSizeChange={onSize} />)
    fireEvent.click(screen.getByRole('button', { name: 'Per page' }))
    fireEvent.click(screen.getByRole('option', { name: '50' }))
    expect(onSize).toHaveBeenCalledWith(50)
    expect(onPage).toHaveBeenCalledWith(1)
  })

  it('Enter on the closed button does not submit the form', () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault())
    render(
      <SelectLookProvider look="themed">
        <form onSubmit={onSubmit}>
          <Select aria-label="Form select" defaultValue="x"><option value="x">X</option></Select>
        </form>
      </SelectLookProvider>,
    )
    fireEvent.keyDown(screen.getByRole('button', { name: 'Form select' }), { key: 'Enter' })
    expect(onSubmit).not.toHaveBeenCalled()
  })
})
