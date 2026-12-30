/**
 * Report Centre: which export cards a person sees and what a card sends.
 * The server applies the same rules (epms-api app/api/v1/reports.py); a card
 * is only offered when its export would be allowed (ISS-0361).
 */

export type ReportKey = 'pr' | 'po' | 'gr' | 'invoices' | 'pa' | 'budget' | 'vendors'

/** The permission of each export — the one its list page (or the Budget
 *  Dashboard) needs. null: any EPMS user. */
export const REPORT_PERMISSION: Record<ReportKey, string | null> = {
  pr: 'view_pr',
  po: 'view_po',
  gr: 'view_gr',
  invoices: 'view_invoice',
  pa: 'view_pa',
  budget: 'view_budget_dashboard',
  vendors: null,
}

/** The cards to show, in page order. `perms` is undefined until the user's
 *  permissions have loaded. */
export function visibleReports(
  role: string | null | undefined,
  perms: Partial<Record<string, boolean>> | undefined,
): ReportKey[] {
  return (Object.keys(REPORT_PERMISSION) as ReportKey[]).filter((key) => {
    const needed = REPORT_PERMISSION[key]
    return needed === null || role === 'system_admin' || !!perms?.[needed]
  })
}

/** Only the dates that are filled in (ISS-0369): an empty one was sent as
 *  `date_from=`, which the API refuses. None = all dates, one = open range. */
export function dateRangeParams(
  range: { date_from: string; date_to: string },
): { date_from?: string; date_to?: string } {
  return {
    ...(range.date_from ? { date_from: range.date_from } : {}),
    ...(range.date_to ? { date_to: range.date_to } : {}),
  }
}
