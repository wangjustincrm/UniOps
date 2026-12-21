// NC's 凭证状态 (voucher state) as shown on screen. One map for the Journal
// Vouchers list (filter + row badge) and the voucher detail modal, which used
// to print the stored code upper-cased ("TEMPSAVE") — ISS-0307.
// NC's states: 正常 / 错误 / 作废 / 暂存, plus "deleted" written by the sync.
export const NC_VOUCHER_STATES = [
  ['normal', 'Normal'], ['error', 'Error'],
  ['discarded', 'Discarded'], ['tempsave', 'Temp-saved'],
  ['deleted', 'Deleted in NC'],
] as const

const LABEL: Record<string, string> = Object.fromEntries(NC_VOUCHER_STATES)

/** "tempsave" → "Temp-saved". An unknown state is shown with a capital first
 *  letter and underscores as spaces, never as the raw code. */
export function ncVoucherStateLabel(state: string | null | undefined): string {
  if (!state) return '—'
  const known = LABEL[state]
  if (known) return known
  const words = state.replace(/_/g, ' ').trim().toLowerCase()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : state
}
