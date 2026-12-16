import { fireEvent, render, screen } from '@testing-library/react'
import { DetailBackButton, DetailHeader, DocAction } from './detail-header'

// ISS-0340: one header for every detail page; every action button has an
// icon, and the same action looks the same in every module (rule A).

describe('DocAction', () => {
  it('draws the icon of its action next to the text', () => {
    render(<DocAction action="edit">Edit</DocAction>)
    const b = screen.getByRole('button', { name: 'Edit' })
    expect(b.querySelector('svg')).not.toBeNull()
    expect(b).toHaveAttribute('data-doc-action', 'edit')
  })

  it('the same action gets the same icon on any page', () => {
    render(<><DocAction action="withdraw">Withdraw</DocAction><DocAction action="withdraw">Withdraw claim</DocAction></>)
    const [a, b] = screen.getAllByRole('button')
    expect(a.querySelector('svg')!.getAttribute('class')).toBe(b.querySelector('svg')!.getAttribute('class'))
  })

  it('a red action stays red even if the page asks for primary', () => {
    render(<DocAction action="delete" variant="primary">Delete</DocAction>)
    expect(screen.getByRole('button', { name: 'Delete' }).className).toContain('text-danger-fg')
  })

  it('a page may make a normal action its main (primary) step', () => {
    render(<DocAction action="edit" variant="primary">Edit</DocAction>)
    expect(screen.getByRole('button', { name: 'Edit' }).className).toContain('bg-accent-fill')
  })

  it('is type="button", so it never submits a form', () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault())
    render(<form onSubmit={onSubmit}><DocAction action="submit">Submit</DocAction></form>)
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }))
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('while loading it shows the spinner instead of the icon and cannot be clicked', () => {
    const onClick = vi.fn()
    render(<DocAction action="approve" loading onClick={onClick}>Approve</DocAction>)
    const b = screen.getByRole('button', { name: 'Approve' })
    expect(b).toBeDisabled()
    expect(b.querySelectorAll('svg')).toHaveLength(1)
    expect(b.querySelector('svg')!.getAttribute('class')).toContain('animate-spin')
  })
})

describe('DetailHeader', () => {
  it('shows back, number + status, subtitle, actions and the action error', () => {
    render(
      <DetailHeader
        back={<DetailBackButton>Back to PR List</DetailBackButton>}
        title="PR-20261208-0001"
        status={<span>Submitted</span>}
        subtitle="Office chairs — Staples"
        actions={<DocAction action="withdraw">Withdraw</DocAction>}
        error="PR is already approved"
      />,
    )
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('PR-20261208-0001')
    expect(screen.getByText('Submitted')).toBeInTheDocument()
    expect(screen.getByText('Office chairs — Staples')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back to PR List' }).querySelector('svg')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Withdraw' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('PR is already approved')
  })

  it('actions wrap and sit under the title on a phone', () => {
    const { container } = render(<DetailHeader title="X" actions={<DocAction action="edit">Edit</DocAction>} />)
    const box = container.querySelector('[data-detail-actions]')!
    expect(box.className).toContain('flex-wrap')
    expect(box.parentElement!.className).toContain('flex-col')
    expect(box.parentElement!.className).toContain('sm:flex-row')
  })

  it('no error box when there is no error', () => {
    render(<DetailHeader title="X" />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
