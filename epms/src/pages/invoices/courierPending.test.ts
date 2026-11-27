import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { notOnThisInvoice } from './courierPending'

// ISS-0271: before Finalize a shipment matched to a line of this invoice is
// still `pending` (FRT-004/008), and the "Still pending — not billed on this
// invoice" list showed it.
describe('courier invoice "Still pending" list (ISS-0271)', () => {
  const pending = [
    { id: 's-nrm', tracking_no: 'TCNRM1118' },   // matched automatically
    { id: 's-prj', tracking_no: 'TCPRJ1118' },   // project shipment, confirmed by hand
    { id: 's-next', tracking_no: 'TCNEXT1118' }, // on no line: comes on the next invoice
  ]
  const lines = [
    { shipment_id: 's-nrm' },
    { shipment_id: 's-prj' },
    { shipment_id: null },                       // pickup / fee / unregistered line
  ]

  it('leaves out shipments a line of this invoice is matched to', () => {
    expect(notOnThisInvoice(pending, lines).map((s) => s.tracking_no)).toEqual(['TCNEXT1118'])
  })

  it('keeps every pending shipment when no line is matched yet', () => {
    expect(notOnThisInvoice(pending, [{ shipment_id: null }])).toEqual(pending)
  })

  it('is empty when every pending shipment is on this invoice', () => {
    expect(notOnThisInvoice(pending.slice(0, 2), lines)).toEqual([])
  })

  it('the invoice page lists the filtered shipments, not the raw pending list', () => {
    const src = fs.readFileSync(path.join(__dirname, 'CourierInvoiceView.tsx'), 'utf8')
    const section = src.slice(src.indexOf('Still pending for') - 400, src.indexOf('Still pending for') + 600)
    expect(section).toContain('stillPending.length > 0')
    expect(section).toContain('stillPending.map(')
    expect(section).not.toMatch(/\bpending\.(length|map)\b/)
  })
})
