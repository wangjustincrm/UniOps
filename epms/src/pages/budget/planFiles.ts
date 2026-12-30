/** BUDGET.md BPIE-001: the plan CSV is named budget-plan-fy{year}-v{version}.csv.
 *  The server sends that name too, but a browser on another origin could not
 *  read it, so every export was saved as budget-plan.csv (ISS-0403). */
export function planCsvFileName(plan: { fiscal_year: number; version: number }): string {
  return `budget-plan-fy${plan.fiscal_year}-v${plan.version}.csv`
}
