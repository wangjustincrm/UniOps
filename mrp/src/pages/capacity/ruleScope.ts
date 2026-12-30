// Which rule scopes the planning engine reads. Product family and line exist
// in the data model but the engine ignores them (MRP.md FR-CAP-05), so a new
// rule cannot choose them and an existing one is marked (ISS-0408). Kept free
// of imports so ruleScope.verify.ts can run it.
import type { CapacityScopeType } from './capacityApi'

const USED: readonly CapacityScopeType[] = ['factory', 'product']

export function isScopeUsed(scope: CapacityScopeType): boolean {
  return USED.includes(scope)
}

/** The scopes to offer: the used ones, plus the one an existing rule already
 *  has, so that opening such a rule shows what it is. */
export function scopeChoices(current: CapacityScopeType | null): CapacityScopeType[] {
  return current && !isScopeUsed(current) ? [...USED, current] : [...USED]
}

export function ruleStatus(rule: { is_active: boolean; scope_type: CapacityScopeType }): 'Active' | 'Inactive' | 'Not used' {
  if (!rule.is_active) return 'Inactive'
  return isScopeUsed(rule.scope_type) ? 'Active' : 'Not used'
}
