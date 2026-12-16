// Exceptions tab of the Invoices page.
/** The variance the invoice page shows (INV-3WM-001: every invoice on the same
 *  PO counted together). The list now carries it for exception rows; the
 *  invoice's own figure is the fallback when it has no allocation (ISS-0401). */
export function exceptionVariance(
  inv: {
    variance?: number | string | null; variance_pct?: number | string | null
    cumulative_variance?: number | string | null; cumulative_variance_pct?: number | string | null
  },
): { amount: number | null; pct: number | null } {
  const amount = inv.cumulative_variance ?? inv.variance
  const pct = inv.cumulative_variance != null ? inv.cumulative_variance_pct : inv.variance_pct
  return {
    amount: amount != null ? Number(amount) : null,
    pct: pct != null ? Number(pct) : null,
  }
}

/** Resolve is the server's POST /invoices/{id}/exception, which needs
 *  epms.invoice.match (or a System Admin) — the page offers it to the same
 *  people (E2). */
export function mayResolveException(
  role: string | undefined,
  perms: Record<string, boolean> | undefined,
): boolean {
  return role === 'system_admin' || !!perms?.['epms.invoice.match']
}
