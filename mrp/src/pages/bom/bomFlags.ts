// Split out of BomTreeNode.tsx so that file only exports components, per
// the repo's react-refresh/only-export-components lint rule.
import type { ExplodeNode } from './bomApi'

export interface FlaggedNode {
  path: string
  material_code: string
  reason: 'missing_bom' | 'cycle_detected' | 'node_limit_reached'
}

/** A node that should have a BOM and has none. The server flags it by material
 *  code for components (a purchased one has none by right); the product the
 *  user chose to explode needs one whatever its code (ISS-0408, FR-BOM-04). */
export function isMissingBom(node: ExplodeNode): boolean {
  return node.missing_bom || (node.level === 0 && !node.version && node.children.length === 0)
}

/** Depth-first walk collecting every flagged node — feeds the page-level
 *  summary banner (mockup's bottom "! S0074-R: ... — cannot explode" line)
 *  so a planner sees every gap in one place, not just buried in the tree. */
export function collectFlags(node: ExplodeNode, path = '0'): FlaggedNode[] {
  const out: FlaggedNode[] = []
  if (isMissingBom(node)) out.push({ path, material_code: node.material_code, reason: 'missing_bom' })
  if (node.cycle_detected) out.push({ path, material_code: node.material_code, reason: 'cycle_detected' })
  if (node.node_limit_reached) out.push({ path, material_code: node.material_code, reason: 'node_limit_reached' })
  node.children.forEach((child, i) => out.push(...collectFlags(child, `${path}.${i}`)))
  return out
}
