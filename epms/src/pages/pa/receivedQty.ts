/**
 * Quantity received per PO line, summed over the PO's goods receipts.
 *
 * qty_received is a NUMERIC(15,4) column and arrives as a string ("4.0000"),
 * although the type says number: `0 + "4.0000"` joined the text into
 * "04.0000" (ISS-0272 point 3). Each figure is read as a number and the sum is
 * kept to the column's 4 decimals, so formatQty shows "4" or "2.5".
 */
export function receivedQtyByPoLine(
  grs: readonly { line_items: readonly { po_line_id: string; qty_received: number | string }[] }[],
): Record<string, number> {
  const out: Record<string, number> = {}
  for (const gr of grs) {
    for (const line of gr.line_items) {
      const q = Number(line.qty_received)
      if (!Number.isFinite(q)) continue
      out[line.po_line_id] = Math.round(((out[line.po_line_id] ?? 0) + q) * 10_000) / 10_000
    }
  }
  return out
}
