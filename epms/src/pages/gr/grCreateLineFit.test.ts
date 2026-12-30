import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

// ISS-0272 point 2: on New GR the Items Received table was wider than its card
// at desktop width and Condition was cut. The two wide cells were the
// "Received · Pending · Open" note on one unbreakable line (~300 px with
// larger figures) and the three Condition radios side by side (~258 px in a
// w-48 column). No DOM in this test setup (environment: node), so the layout
// rule is checked in the source; the widths were measured in the browser.
describe('New GR Items Received table fits its card (ISS-0272)', () => {
  const src = fs.readFileSync(path.join(__dirname, 'GrCreatePage.tsx'), 'utf8')

  it('the open-quantity note is no longer one unbreakable line', () => {
    expect(src).not.toMatch(/Received \{line\.already_received\} · Pending/)
    expect(src).toContain('<div className="whitespace-nowrap">Received {line.already_received}</div>')
    expect(src).toContain('<div className="whitespace-nowrap">Pending {line.pending}</div>')
    expect(src).toContain('<div className="whitespace-nowrap">Open {line.open}</div>')
  })

  it('the Condition choices are stacked', () => {
    const cond = src.slice(src.indexOf('{CONDITION_OPTIONS.map((opt) => (') - 120, src.indexOf('{CONDITION_OPTIONS.map((opt) => ('))
    expect(cond).toContain('className="flex flex-col gap-1"')
  })

  it('the table still scrolls inside its card on narrow screens (PRD §4.2)', () => {
    const items = src.slice(src.indexOf('Items Received'), src.indexOf('Total Received Value'))
    expect(items).toContain('<div className="overflow-x-auto">')
  })
})
