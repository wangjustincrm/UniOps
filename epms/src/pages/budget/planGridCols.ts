/** ISS-0447 A4: amounts in the Budget Plan editor are never cut. Each month /
 *  quarter / year column is at least as wide as the longest amount it shows
 *  (rows and totals), so a locked month ("CA$185.50" beside the lock) is not
 *  shortened to "CA$185…". Amounts are font-mono text-xs: about 7.5 px a
 *  character. The extra is the rest of the cell: the lock button (padding 20 +
 *  icon 12 + gap 8) or the input (padding, frame, number arrows) for a month,
 *  the padding for a quarter / year. The old fixed widths stay the least.
 *
 *  Grid template: [Account name | 12 × month | Q1-Q4 | Year]. */
export const MONO_XS_CHAR_PX = 7.5

export function planGridCols(longest: { month: number; quarter: number; year: number }): string {
  const px = (chars: number, extra: number, least: number) =>
    Math.max(least, Math.ceil(chars * MONO_XS_CHAR_PX + extra))
  return `280px repeat(12, minmax(${px(longest.month, 44, 90)}px, 1fr)) repeat(4, ${px(longest.quarter, 20, 100)}px) ${px(longest.year, 20, 110)}px`
}
