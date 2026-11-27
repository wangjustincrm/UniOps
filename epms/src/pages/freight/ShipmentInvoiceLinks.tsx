import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import type { ShipmentInvoiceRef } from './shipmentInvoices'

/** The invoices that billed a shipment, each linking to its invoice, comma-separated. */
export function ShipmentInvoiceLinks({ invoices, empty }: { invoices: ShipmentInvoiceRef[]; empty: ReactNode }) {
  if (invoices.length === 0) return <>{empty}</>
  return (
    <span className="inline-flex flex-wrap gap-x-1">
      {invoices.map((inv, i) => (
        <span key={inv.id}>
          <Link to={`/invoices/${inv.id}`} className="font-mono text-primary-700 hover:underline">
            {inv.label}
          </Link>
          {i < invoices.length - 1 && ','}
        </span>
      ))}
    </span>
  )
}
