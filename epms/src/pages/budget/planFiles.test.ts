import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { planCsvFileName } from './planFiles'

describe('plan CSV file name (BPIE-001, ISS-0403)', () => {
  it('carries the year and the version', () => {
    expect(planCsvFileName({ fiscal_year: 2024, version: 2 })).toBe('budget-plan-fy2024-v2.csv')
  })
  it('is what the plan page saves the export as', () => {
    const src = fs.readFileSync(path.join(__dirname, 'BudgetPlanEditPage.tsx'), 'utf8')
    expect(src).toMatch(/exportPlan\(plan\.id, planCsvFileName\(plan\)\)/)
  })
})
