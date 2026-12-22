import { todayISO } from '@/lib/utils'

/** Placeholder while the company config is still loading: around the plant's
 *  current calendar year (company time zone). */
function loadingYearOptions(): number[] {
  const currentYear = Number(todayISO().slice(0, 4))
  return [currentYear + 1, currentYear, currentYear - 1, currentYear - 2]
}

/**
 * Fiscal years for the budget year selectors, newest first.
 *
 * BCFG-001: once the config has loaded, an empty (or missing) list means NO
 * years, and plan creation is blocked with a message to ask an administrator
 * (ISS-0420). The placeholder years only fill the wait while it loads.
 */
export function fiscalYearOptions(
  config: { budget_admin_config?: { available_fiscal_years?: number[] } | null } | undefined,
): number[] {
  if (!config) return loadingYearOptions()
  const stored = config.budget_admin_config?.available_fiscal_years
  // Configured order is ascending; the dropdown / filter prefers newest first.
  return Array.isArray(stored) ? [...stored].sort((a, b) => b - a) : []
}
