import type { FreightShipment } from '@/services/freight'

export interface ShipmentInvoiceRef {
  id: string
  label: string
}

/**
 * Every finalised invoice that billed a shipment, oldest first (ISS-0294):
 * a later invoice that only carries an adjustment for it is listed too.
 * Falls back to the single latest invoice when the API sends no list.
 */
export function shipmentInvoices(
  s: Pick<FreightShipment, 'invoice_id' | 'invoice_number' | 'billed_invoices'>,
): ShipmentInvoiceRef[] {
  const list = s.billed_invoices ?? []
  if (list.length > 0) {
    return list.map((inv) => ({ id: inv.id, label: inv.invoice_number ?? 'Invoice' }))
  }
  return s.invoice_id ? [{ id: s.invoice_id, label: s.invoice_number ?? 'Invoice' }] : []
}

/**
 * The "Billed before" badge of a courier invoice line (ISS-0294). The server
 * sends where the shipment was billed before as text — every other finalised
 * invoice and the total billed there, e.g. "X, Z ($15.00)" — and it is shown
 * as it is. It is not a date (it was once read as one: "Billed before on —").
 */
export function billedBeforeLabel(previouslyBilledOn: string | null | undefined): string {
  return previouslyBilledOn ? `Billed before on ${previouslyBilledOn}` : 'Billed before'
}
