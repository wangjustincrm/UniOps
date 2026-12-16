/**
 * One-or-more email addresses in a single field ("ap@x.com; cfo@x.com"),
 * separated by commas or semicolons (FIN-REM-05, ISS-0393).
 *
 * Same rule as epms/src/lib/emailList.ts (vendor form) and
 * `finance-api/app/crud/remittance.py::normalize_recipients` (applied when the
 * remittance email is sent) — keep them in sync.
 */

const ONE_ADDRESS = /^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/

export interface EmailListResult {
  /** Entries that are not a usable email address; empty when all are fine. */
  invalid: string[]
  /** Saved form `a@x.com, b@x.com` — the only separator mail servers accept. */
  normalized: string
}

export function parseEmailList(raw: string): EmailListResult {
  const parts = raw.split(/[,;]/).map((p) => p.trim()).filter((p) => p !== '')
  return { invalid: parts.filter((p) => !ONE_ADDRESS.test(p)), normalized: parts.join(', ') }
}
