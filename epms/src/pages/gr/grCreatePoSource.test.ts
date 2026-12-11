import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * ISS-0358: New GR took its POs from GET /po, which is empty without View PO —
 * so Warehouse Staff, who hold Receive Goods and View GR only, could pick no
 * PO at all, and a ?poId= link (GET /po/{id}) found nothing either.
 */
describe('New GR takes its POs from the receiving endpoints (ISS-0358)', () => {
  const src = fs.readFileSync(path.join(__dirname, 'GrCreatePage.tsx'), 'utf8')

  it('uses no PO-list or PO-detail query', () => {
    expect(src).not.toMatch(/@\/hooks\/usePos/)
    expect(src).not.toMatch(/\busePos?\(/)
    expect(src).toContain('useReceivablePos()')
  })

  it('a picked PO and a linked one take the same path', () => {
    expect(src).toContain("useState(preselectedPoId)")
    expect(src).toContain('useReceivablePo(selectedPoId)')
  })

  it('offers "Open the PO" only to someone who can open it', () => {
    expect(src).toContain("const canOpenPo = user?.role === 'system_admin' || !!perms?.view_po")
    expect(src).toContain('&& canOpenPo ? (')
  })
})
