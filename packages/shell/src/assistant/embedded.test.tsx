/**
 * ISS-0405: a page shown inside another module (Finance opening an OA claim, an
 * EPMS payment or the Budget pages in a frame) drew its own Assistant button on
 * top of the outer page's. PORTAL.md UI-EMB-001: an embedded page shows only
 * the page content, so only the outer button stays.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { Assistant } from './Assistant'

afterEach(() => vi.unstubAllGlobals())

const marked = () => document.documentElement.hasAttribute('data-assistant-launcher')

describe('Assistant on an embedded page', () => {
  it('shows the button on a page of its own', () => {
    render(<Assistant ask={vi.fn() as never} />)
    expect(screen.getAllByRole('button')).toHaveLength(1)
    expect(marked()).toBe(true)
  })

  it('draws nothing inside a frame, and leaves no empty room for a button', () => {
    vi.stubGlobal('top', {})
    const { container } = render(<Assistant ask={vi.fn() as never} />)
    expect(screen.queryAllByRole('button')).toHaveLength(0)
    expect(container.innerHTML).toBe('')
    expect(marked()).toBe(false)
  })
})
