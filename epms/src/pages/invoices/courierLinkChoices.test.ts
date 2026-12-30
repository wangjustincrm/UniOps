import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { linkChoices } from './courierPending'

// ISS-0294: a shipment line's "Registered under another number…" list offered
// the shipment that line 1 of the same invoice was already matched to (it stays
// pending until Finalize), so one shipment ended up on two shipment lines.
describe('"Registered under another number…" choices (ISS-0294)', () => {
  const pending = [
    { id: 's-a', tracking_no: '1ZAAAAAAAAAAAAAA01' }, // matched to line 1
    { id: 's-b', tracking_no: '1ZBBBBBBBBBBBBBB02' }, // on no line
    { id: 's-c', tracking_no: '1ZCCCCCCCCCCCCCC03' }, // only an adjustment follows it
  ]
  const lines = [
    { id: 'l1', charge_type: 'shipment', shipment_id: 's-a' },
    { id: 'l2', charge_type: 'shipment', shipment_id: null },   // Not registered
    { id: 'l3', charge_type: 'adjustment', shipment_id: 's-c' },
    { id: 'l4', charge_type: 'adjustment', shipment_id: null },
  ]

  it('a shipment line is not offered a shipment another shipment line already has', () => {
    expect(linkChoices(pending, lines, lines[1]).map((s) => s.id)).toEqual(['s-b', 's-c'])
  })

  it('an adjustment line keeps every pending shipment (FRT-006)', () => {
    expect(linkChoices(pending, lines, lines[3]).map((s) => s.id)).toEqual(['s-a', 's-b', 's-c'])
  })

  it("a line's own shipment does not count against it", () => {
    expect(linkChoices(pending, lines, lines[0]).map((s) => s.id)).toEqual(['s-a', 's-b', 's-c'])
  })

  it('the charge row builds its list from linkChoices, not the raw pending list', () => {
    const src = fs.readFileSync(path.join(__dirname, 'CourierInvoiceView.tsx'), 'utf8')
    const row = src.slice(src.indexOf('function LineRow('), src.indexOf('function InvoicePdfPanel('))
    expect(row).toContain('linkChoices(pending, inv.lines, l)')
    const menu = row.slice(row.indexOf('Registered under another number'), row.indexOf('</Select>', row.indexOf('Registered under another number')))
    expect(menu).toContain('choices.map(')
    expect(menu).not.toMatch(/\bpending\.map\b/)
  })
})
