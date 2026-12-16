import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

// ISS-0310: the courier invoice's matching view was wider than its card at
// desktop width (1536 px window: 1008 px table in a 917 px card), so the Cost
// Center column needed sideways scrolling. Measured on the test site after the
// change: the table fits the card (917 px). These checks keep the pieces that
// make it fit.
describe('courier invoice Charges table fits its card (ISS-0310)', () => {
  const page = fs.readFileSync(path.join(__dirname, 'CourierInvoiceView.tsx'), 'utf8')

  it('shows the date under the type instead of in its own column', () => {
    expect(page).toContain("'Type / Date'")
    expect(page).not.toMatch(/'Tracking No', 'Date'/)
    expect(page).toMatch(/colSpan=\{4\} className="text-fg-muted">Lines total/)
  })

  it('keeps the inputs and the cost center narrow', () => {
    expect(page).toContain('className="w-36 font-mono"')
    expect(page).toContain('inputSize="sm" className="w-20 text-right font-mono"')
    expect(page).toContain('inputSize="sm" className="w-16 text-right font-mono"')
    expect(page).toContain('className="min-w-44"')
    expect(page).not.toContain('min-w-56')
    // A long Billed before label wraps instead of widening the Match column.
    expect(page).toContain("className={l.match_status === 'duplicate_billing' ? 'whitespace-normal' : undefined}")
  })
})
