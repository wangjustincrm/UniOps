/**
 * Run with:  npx tsx src/pages/capacity/ruleScope.verify.ts   (from mrp/)
 * (mrp has no test framework; same convention as closedWeek.verify.ts)
 */
import { ruleStatus, scopeChoices } from './ruleScope'

let failures = 0
function check(name: string, cond: boolean) {
  console.log(`${cond ? '  ok' : 'FAIL'}  ${name}`)
  if (!cond) failures++
}

check('a new rule offers factory and product only', scopeChoices(null).join() === 'factory,product')
check('so does an existing factory or product rule',
  scopeChoices('factory').join() === 'factory,product' && scopeChoices('product').join() === 'factory,product')
check('an existing line rule keeps its own scope readable', scopeChoices('line').join() === 'factory,product,line')
check('and a product family rule', scopeChoices('product_family').join() === 'factory,product,product_family')

check('a rule the plan reads shows Active', ruleStatus({ is_active: true, scope_type: 'product' }) === 'Active')
check('a rule the plan ignores shows Not used', ruleStatus({ is_active: true, scope_type: 'line' }) === 'Not used'
  && ruleStatus({ is_active: true, scope_type: 'product_family' }) === 'Not used')
check('a switched-off rule shows Inactive', ruleStatus({ is_active: false, scope_type: 'line' }) === 'Inactive')

if (failures) throw new Error(`${failures} check(s) failed`)
console.log('ruleScope.verify: all checks passed')
