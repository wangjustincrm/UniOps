/**
 * Run with:  npx tsx src/pages/bom/bomFlags.verify.ts   (from mrp/)
 * (mrp has no test framework; same convention as weekColumns.verify.ts)
 */
import type { ExplodeNode } from './bomApi'
import { collectFlags } from './bomFlags'

let failures = 0
function check(name: string, cond: boolean) {
  console.log(`${cond ? '  ok' : 'FAIL'}  ${name}`)
  if (!cond) failures++
}

function node(material_code: string, over: Partial<ExplodeNode> = {}): ExplodeNode {
  return {
    material_code, name: null, bom_type: null, level: 0, qty_per: '1', qty_accumulated: '1',
    uom: 'KG', qty_per_batch: null, parent_batch_output_qty: null, batch_output_qty: null,
    qty_per_secondary: null, uom_secondary: null, scrap_rate: '0', version: null,
    version_candidates_count: 0, missing_bom: false, cycle_detected: false,
    node_limit_reached: false, children: [], ...over,
  }
}
const flagged = (root: ExplodeNode) => collectFlags(root).map((f) => `${f.path} ${f.material_code} ${f.reason}`).join('|')

check('a chosen product without a BOM is flagged', flagged(node('FG1')) === '0 FG1 missing_bom')
check('once, also when the server flagged it', flagged(node('S0001', { missing_bom: true })) === '0 S0001 missing_bom')
check('a product with a BOM and purchased components is clean',
  flagged(node('S0002', { version: '1', children: [node('CR1', { level: 1 }), node('CP1', { level: 1 })] })) === '')
check('a component is flagged only when the server says so',
  flagged(node('S0003', { version: '1', children: [
    node('CR1', { level: 1 }), node('S0003-R', { level: 1, missing_bom: true })] }))
    === '0.1 S0003-R missing_bom')

if (failures) throw new Error(`${failures} check(s) failed`)
console.log('bomFlags.verify: all checks passed')
