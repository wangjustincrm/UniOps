// Who may open Finance → Budget → Budget Config: users whose PRIMARY role is
// one of these (BUDGET.md §4.6 "The page opens for users whose primary role is
// System Admin, Finance Manager or AP Clerk"). The page and the Finance menu
// read this one list, so the menu no longer offers the page to someone it then
// turns away (ISS-0306).
export const BUDGET_CONFIG_ROLES: readonly string[] = ['system_admin', 'finance_manager', 'ap_clerk']

export function canOpenBudgetConfig(role: string | null | undefined): boolean {
  return !!role && BUDGET_CONFIG_ROLES.includes(role)
}
