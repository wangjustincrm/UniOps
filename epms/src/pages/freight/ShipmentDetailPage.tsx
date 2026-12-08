import { useState, type ReactNode } from 'react'
import { useParams } from 'react-router-dom'
import { Loader2 } from 'lucide-react'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { NotFoundState } from '@/components/shared/NotFoundState'
import { formatDate } from '@/lib/utils'
import { useFreightShipment } from '@/hooks/useFreight'
import { ProjectBadge, ShipmentStatusBadge } from './freightUi'
import { ShipmentAttachmentsPanel } from './ShipmentAttachments'
import { ShipmentInvoiceLinks } from './ShipmentInvoiceLinks'
import { shipmentInvoices } from './shipmentInvoices'
import { ShipmentDialog } from './ShipmentsTab'
import { Card, DetailHeader, DetailBackButton, DocAction } from '@uniops/shell'

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs font-medium text-fg-muted">{label}</dt>
      <dd className="text-sm text-fg">{children}</dd>
    </div>
  )
}

/** Freight → Shipments → View. Who may open it is who may see the shipment in
 *  the list (own shipments for a registrar, all for a freight manager). */
export default function ShipmentDetailPage() {
  const { id } = useParams<{ id: string }>()
  const { data: s, isPending, isError } = useFreightShipment(id)
  const [editing, setEditing] = useState(false)
  useDocTabTitle(s ? `Shipment ${s.tracking_no}` : undefined)

  if (isPending) {
    return (
      <div className="flex items-center justify-center py-24">
        <Loader2 className="h-6 w-6 animate-spin text-fg-faint" />
      </div>
    )
  }
  if (isError || !s) {
    return (
      <NotFoundState
        title="Shipment Not Found"
        message="This shipment does not exist, or it is not one you can see."
        backTo="/freight" backLabel="Back to Freight"
      />
    )
  }
  const invoices = shipmentInvoices(s)

  return (
    <div className="flex flex-col gap-6">
      <DetailHeader
        back={<BackLink to="/freight"><DetailBackButton>Back to Freight</DetailBackButton></BackLink>}
        title={s.tracking_no}
        status={<ShipmentStatusBadge status={s.status} />}
        subtitle={<>{s.carrier_code ?? '—'} shipment · registered by {s.created_by_name ?? '—'} on {formatDate(s.created_at)}</>}
        actions={s.status === 'pending' && (
          <DocAction action="edit" onClick={() => setEditing(true)}>Edit</DocAction>
        )}
      />

      <Card className="p-5">
        <h2 className="mb-4 text-sm font-semibold text-fg-secondary">Shipment</h2>
        <dl className="grid grid-cols-1 gap-x-8 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Carrier">{s.carrier_code ?? '—'}</Field>
          <Field label="Tracking No"><span className="font-mono">{s.tracking_no}</span></Field>
          <Field label="Direction">
            {s.direction === 'outbound' ? 'Outbound (we send)' : 'Inbound (sent to us, we pay)'}
          </Field>
          {s.is_project ? (
            <Field label="Project">
              <ProjectBadge className="mr-1.5" />
              <span className="whitespace-pre-wrap">{s.project_info}</span>
              <div className="mt-0.5 text-xs text-fg-muted">The cost center is set when the carrier's invoice is matched</div>
            </Field>
          ) : (<>
            <Field label="Department">{s.department_name ?? '—'}</Field>
            <Field label="Cost Center">
              {s.cost_center_code ? `${s.cost_center_code} — ${s.cost_center_name ?? ''}` : '—'}
            </Field>
          </>)}
          <Field label="Recorded">
            {s.source === 'from_invoice' ? 'Added while matching an invoice' : 'Registered at ship time'}
          </Field>
          <Field label="Ship Date">{s.ship_date ? formatDate(s.ship_date) : <span className="text-fg-muted">Filled from the invoice once billed</span>}</Field>
          <Field label={invoices.length > 1 ? 'Invoices' : 'Invoice'}>
            <ShipmentInvoiceLinks invoices={invoices} empty={<span className="text-fg-muted">Not billed yet</span>} />
          </Field>
          <Field label="Billed (before tax)">
            {s.billed_amount != null
              ? Number(s.billed_amount).toLocaleString('en-CA', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
              : '—'}
            {invoices.length > 1 && (
              <div className="mt-0.5 text-xs text-fg-muted">Total of its lines on {invoices.length} invoices</div>
            )}
          </Field>
          <div className="sm:col-span-2 lg:col-span-3">
            <Field label="Note">
              {s.note ? <span className="whitespace-pre-wrap">{s.note}</span> : <span className="text-fg-muted">—</span>}
            </Field>
          </div>
        </dl>
      </Card>

      <Card className="p-5">
        <h2 className="mb-1 text-sm font-semibold text-fg-secondary">Attachments</h2>
        <p className="mb-4 text-xs text-fg-muted">
          {s.status === 'void'
            ? 'This shipment is void — its files can be viewed but not changed.'
            : 'The scanned shipping label and any supporting documents.'}
        </p>
        <ShipmentAttachmentsPanel shipmentId={s.id} editable={s.status !== 'void'} />
      </Card>

      {editing && <ShipmentDialog shipment={s} onClose={() => setEditing(false)} />}
    </div>
  )
}
