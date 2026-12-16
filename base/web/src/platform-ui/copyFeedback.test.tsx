import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CopyButton } from './primitives/Copy'

// UX round 4 L1: a copy says it worked in words, read out (a live region), not only by a changed icon.
describe('CopyButton', () => {
  afterEach(() => vi.restoreAllMocks())

  it('says "Copied" in a live region after the clipboard took it', async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => undefined) } })
    render(<CopyButton text="Ben Patel" label="Copy Ben Patel" />)
    expect(screen.getByRole('status')).toHaveTextContent('')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy Ben Patel' })) })
    expect(screen.getByRole('status')).toHaveTextContent('Copied')                        // admit
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('Ben Patel')
  })

  it('deny: a refused clipboard says so, never "Copied"', async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn(async () => { throw new Error('denied') }) } })
    render(<CopyButton text="Ben Patel" label="Copy Ben Patel" />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy Ben Patel' })) })
    expect(screen.getByRole('status')).toHaveTextContent('Could not copy')
    expect(screen.getByRole('status')).not.toHaveTextContent('Copied')
  })
})
