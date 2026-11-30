// Role display names for every UniOps web app — one table, so a user's role
// reads the same in every module's header (ISS-0307: Portal showed
// "Finance Bp", EPMS "Finance bp").
//
// Labels are PORTAL.md §4.2 "Roles" (Code → Label), the same names Portal's
// User Management and Access Control already use (ISS-0175). Supervisor and
// Director are derived roles; §4.2 lists them in one row, "Supervisor / Director".

export const ROLE_LABELS: Readonly<Record<string, string>> = {
  requester: 'Requester',
  dept_admin: 'Department Admin',
  dept_manager: 'Department Manager',
  supervisor: 'Supervisor',
  director: 'Director',
  gm: 'General Manager',
  opm: 'Operations Manager',
  procurement_officer: 'Procurement Officer',
  procurement_manager: 'Procurement Manager',
  warehouse_staff: 'Warehouse Staff',
  ap_clerk: 'AP Clerk',
  finance_bp: 'Finance BP',
  finance_manager: 'Finance Manager',
  finance_director: 'Finance Director',
  vendor_manager: 'Vendor Manager',
  cfo: 'CFO',
  auditor: 'Auditor',
  erp_pa_officer: 'ERP PA Officer',
  payment_officer: 'Payment Officer',
  hr: 'HR',
  system_admin: 'System Admin',
}

/**
 * A role code as people read it: the PORTAL.md §4.2 label, or for a code not
 * in that table (a module-only role) its words title-cased
 * ("zone_manager" → "Zone Manager"). Empty for no role.
 */
export function roleLabel(code?: string | null): string {
  if (!code) return ''
  const known = ROLE_LABELS[code]
  if (known) return known
  return code
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ')
}
