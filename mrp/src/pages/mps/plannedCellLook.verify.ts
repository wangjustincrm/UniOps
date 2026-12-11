/**
 * Run with:  npx tsx src/pages/mps/plannedCellLook.verify.ts   (from mrp/)
 * (mrp has no test framework; same convention as weekColumns.verify.ts)
 */
import { FROZEN_NOTE, plannedCellTitle, plannedCellTone } from './plannedCellLook'

let failures = 0
function check(name: string, cond: boolean) {
  console.log(`${cond ? '  ok' : 'FAIL'}  ${name}`)
  if (!cond) failures++
}

const plain = { gap: false, isFrozen: false, shortfall: false, isMaintenance: false }
const GREY = 'bg-surface-strong'
check('an ordinary cell is green', plannedCellTone(plain).startsWith('bg-success-soft'))
check('a frozen cell with production is grey', plannedCellTone({ ...plain, isFrozen: true }).startsWith(GREY))
check('a frozen cell stays grey with a lead shortfall',
  plannedCellTone({ ...plain, isFrozen: true, shortfall: true }).startsWith(GREY))
check('a lead shortfall outside the zone is amber', plannedCellTone({ ...plain, shortfall: true }).startsWith('bg-warning-soft'))
check('a closed week is grey', plannedCellTone({ ...plain, isMaintenance: true }).startsWith(GREY))
check('a gap is red everywhere',
  plannedCellTone({ gap: true, isFrozen: true, shortfall: true, isMaintenance: true }).startsWith('bg-danger-soft'))

check('a frozen tooltip says frozen first', plannedCellTitle(true, 'For 2026-12 demand', null) === `${FROZEN_NOTE} · For 2026-12 demand`)
check('a frozen tooltip without anything else', plannedCellTitle(true, undefined) === FROZEN_NOTE)
check('other tooltips are unchanged', plannedCellTitle(false, 'A', undefined, 'B') === 'A · B')
check('nothing to say: no tooltip', plannedCellTitle(false, null) === undefined)

if (failures) throw new Error(`${failures} check(s) failed`)
console.log('plannedCellLook.verify: all checks passed')
