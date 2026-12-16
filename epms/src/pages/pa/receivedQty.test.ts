import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { receivedQtyByPoLine } from './receivedQty'
import { formatQty } from '@/lib/utils'

// ISS-0272 point 3: Edit PA → PO Line Items showed "04.0000 pcs" for 4 received.
describe('received quantity per PO line on Edit PA (ISS-0272)', () => {
  it('reads the API strings as numbers: 4.0000 shows as 4, not 04.0000', () => {
    const r = receivedQtyByPoLine([{ line_items: [{ po_line_id: 'l1', qty_received: '4.0000' }] }])
    expect(r.l1).toBe(4)
    expect(formatQty(r.l1)).toBe('4')
  })

  it('adds up several GRs of the same line, decimals kept', () => {
    const r = receivedQtyByPoLine([
      { line_items: [{ po_line_id: 'l1', qty_received: '2.5000' }, { po_line_id: 'l2', qty_received: '3.0000' }] },
      { line_items: [{ po_line_id: 'l1', qty_received: '1.0000' }] },
    ])
    expect(formatQty(r.l1)).toBe('3.5')
    expect(formatQty(r.l2)).toBe('3')
  })

  it('no floating-point tail in the sum', () => {
    const r = receivedQtyByPoLine([
      { line_items: [{ po_line_id: 'l1', qty_received: '0.1000' }] },
      { line_items: [{ po_line_id: 'l1', qty_received: '0.2000' }] },
    ])
    expect(formatQty(r.l1)).toBe('0.3')
  })

  it('a line with no GR line has no entry', () => {
    expect(receivedQtyByPoLine([]).l1).toBeUndefined()
  })

  it('Edit PA uses the helper and formatQty for the Received column and note', () => {
    const src = fs.readFileSync(path.join(__dirname, 'PaEditPage.tsx'), 'utf8')
    expect(src).toContain('receivedQtyByPoLine(poGrs)')
    expect(src).toContain('`Received (${formatQty(receivedQty)} ${line.unit})`')
    expect(src).toContain('`${formatQty(receivedQty)} ${line.unit}`')
  })
})
