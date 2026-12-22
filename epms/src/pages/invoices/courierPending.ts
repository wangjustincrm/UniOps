/**
 * The carrier's pending shipments that no line of this invoice is matched to —
 * the "Still pending" list on a courier invoice. A shipment stays `pending`
 * until the invoice is finalised (FRT-004, FRT-008), so the pending list of the
 * carrier still holds the shipments this invoice's lines already matched; they
 * are billed on this invoice and must not be listed as "not billed on this
 * invoice" (ISS-0271).
 */
export function notOnThisInvoice<S extends { id: string }>(
  pending: readonly S[],
  lines: readonly { shipment_id: string | null }[],
): S[] {
  const matched = new Set(lines.map((l) => l.shipment_id).filter((sid): sid is string => !!sid))
  return pending.filter((s) => !matched.has(s.id))
}

/**
 * The shipments a line's "Registered under another number…" list offers. A
 * shipment is billed by one shipment line only (design §6.2), so a SHIPMENT
 * line is not offered a shipment that another shipment line of this invoice is
 * already matched to — the server refuses that link (ISS-0294). Adjustment
 * lines keep every pending shipment: an adjustment follows its shipment
 * (FRT-006).
 */
export function linkChoices<S extends { id: string }>(
  pending: readonly S[],
  lines: readonly { id: string; charge_type: string; shipment_id: string | null }[],
  line: { id: string; charge_type: string },
): S[] {
  if (line.charge_type !== 'shipment') return [...pending]
  const taken = new Set(
    lines
      .filter((o) => o.id !== line.id && o.charge_type === 'shipment')
      .map((o) => o.shipment_id)
      .filter((sid): sid is string => !!sid),
  )
  return pending.filter((s) => !taken.has(s.id))
}
