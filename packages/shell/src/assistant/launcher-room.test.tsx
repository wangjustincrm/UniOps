/**
 * ISS-0306: the floating launcher covered the last row of a page (Data
 * Maintenance Edit / Delete, OA Travel pager). While it is mounted it marks
 * <html>, and tokens.css then leaves room under every page's scroll box.
 */
import { describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { render } from '@testing-library/react'
import { Assistant } from './Assistant'

describe('room for the Assistant launcher', () => {
  it('marks <html> while the launcher is mounted, and clears it after', () => {
    const { unmount } = render(<Assistant ask={vi.fn() as never} />)
    expect(document.documentElement.hasAttribute('data-assistant-launcher')).toBe(true)
    unmount()
    expect(document.documentElement.hasAttribute('data-assistant-launcher')).toBe(false)
  })

  it('tokens.css pads every page scroll box while marked, on screen only', () => {
    const here = dirname(fileURLToPath(import.meta.url))
    const css = readFileSync(resolve(here, '../../tokens.css'), 'utf8')
    const block = css.slice(css.indexOf('@media screen'))
    expect(block).toMatch(/html\[data-assistant-launcher\]\s*\{\s*--assistant-clearance:\s*5rem;/)
    expect(block).toMatch(/html\[data-assistant-launcher\] \[data-print-page\]\s*\{\s*padding-bottom:\s*var\(--assistant-clearance\);/)
  })
})
