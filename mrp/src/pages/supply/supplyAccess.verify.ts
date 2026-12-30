/**
 * Run with:  npx tsx src/pages/supply/supplyAccess.verify.ts   (from mrp/)
 * (mrp has no test framework; same convention as weekColumns.verify.ts)
 *
 * ISS-0424: Supply Parameters opens only for mrp.report.view (FR-ACC-02).
 */
import { canViewMrpReports } from '@/lib/mrpAccess'

let failures = 0
function check(name: string, cond: boolean) {
  console.log(`${cond ? '  ok' : 'FAIL'}  ${name}`)
  if (!cond) failures++
}

const perms = (roles: string[], keys: string[]) => ({
  roles,
  permissions: Object.fromEntries(['mrp.report.view', 'mrp.param.write', 'mrp.demand.write']
    .map((k) => [k, keys.includes(k)])),
})

check('not loaded yet: no access', canViewMrpReports(undefined) === false)
check('no MRP key: no access', canViewMrpReports(perms(['requester'], [])) === false)
check('mrp.param.write alone does not open a read screen',
  canViewMrpReports(perms(['requester'], ['mrp.param.write'])) === false)
check('mrp.report.view opens it', canViewMrpReports(perms(['planner'], ['mrp.report.view'])) === true)
check('granted through an additional role (role union)',
  canViewMrpReports(perms(['requester', 'planner'], ['mrp.report.view'])) === true)
check('System Admin always', canViewMrpReports(perms(['system_admin'], [])) === true)

if (failures) {
  console.log(`\n${failures} check(s) failed`)
  process.exit(1)
}
console.log('\nall checks passed')
