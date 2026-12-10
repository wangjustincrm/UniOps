import type { OrderDetail } from '../ordersApi'

/** The lines the PO gave no price for. */
export const unpriced = (o: OrderDetail) => o.lines.filter((ln) => !ln.removed && ln.unit_price == null)

/** A retailer order whose 940 has not gone: its PO's date and missing prices can be filled in (the server's FILLABLE). */
export const poDetailsFillable = (o: OrderDetail) => o.source_type === 'EDI_850' && !o.historical && !o.shadow
  && ['Review', 'Pending', '940 Failed'].includes(o.fulfillment_status)
export const poDetailsMissing = (o: OrderDetail) => !o.requested_delivery_date || (o.invoice_status !== 'Not Required' && unpriced(o).length > 0)
