import { useState } from 'react'
import { useParams } from 'react-router-dom'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { NotFoundState } from '@/components/shared/NotFoundState'
import { formatDate } from '@/lib/utils'
import { useFreightShipment } from '@/hooks/useFreight'
import { ProjectBadge, ShipmentStatusBadge } from './freightUi'
import { ShipmentAttachmentsPanel } from './ShipmentAttachments'
import { ShipmentInvoiceLinks } from './ShipmentInvoiceLinks'
import { shipmentInvoices } from './shipmentInvoices'
import { ShipmentDialog } from './ShipmentsTab'
import { Card, DetailHeader, DetailBackButton, DocAction, LoadingState, DescriptionList, docTabTitle } from '@uniops/shell'

/** Freight → Shipments → View. Who may open it is who may see the shipment in
 *  the list (own shipments for a registrar, all for a freight manager). */
export default function ShipmentDetailPage() {
  const { id } = useParams<{ id: string }>()
  const { data: s, isPending, isError } = useFreightShipment(id)
  const [editing, setEditing] = useState(false)
  useDocTabTitle(docTabTitle('Shipment', { loading: isPending, found: !!s, number: s?.tracking_no, prefix: 'Shipment ' }))

  if (isPending) {
    return (
      <LoadingState className="py-24" />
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
        <DescriptionList
          columns={3}
          className="gap-x-8 sm:grid-cols-2 lg:grid-cols-3"
          items={[
            { label: 'Carrier', value: s.carrier_code ?? '—' },
            { label: 'Tracking No', value: <span className="font-mono">{s.tracking_no}</span> },
            { label: 'Direction', value: s.direction === 'outbound' ? 'Outbound (we send)' : 'Inbound (sent to us, we pay)' },
            ...(s.is_project ? [
              { label: 'Project', value: <>
                <ProjectBadge className="mr-1.5" />
                <span className="whitespace-pre-wrap">{s.project_info}</span>
                <div className="mt-0.5 text-xs text-fg-muted">The cost center is set when the carrier's invoice is matched</div>
              </> },
            ] : [
              { label: 'Department', value: s.department_name ?? '—' },
              { label: 'Cost Center', value: s.cost_center_code ? `${s.cost_center_code} — ${s.cost_center_name ?? ''}` : '—' },
            ]),
            { label: 'Recorded', value: s.source === 'from_invoice' ? 'Added while matching an invoice' : 'Registered at ship time' },
            { label: 'Ship Date', value: s.ship_date ? formatDate(s.ship_date) : <span className="text-fg-muted">Filled from the invoice once billed</span> },
            { label: invoices.length > 1 ? 'Invoices' : 'Invoice',
              value: <ShipmentInvoiceLinks invoices={invoices} empty={<span className="text-fg-muted">Not billed yet</span>} /> },
            { label: 'Billed (before tax)', value: <>
              {s.billed_amount != null
                ? Number(s.billed_amount).toLocaleString('en-CA', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
                : '—'}
              {invoices.length > 1 && (
                <div className="mt-0.5 text-xs text-fg-muted">Total of its lines on {invoices.length} invoices</div>
              )}
            </> },
          ]}
        />
        <DescriptionList
          columns={1}
          className="mt-4"
          items={[{
            label: 'Note',
            value: s.note ? <span className="whitespace-pre-wrap">{s.note}</span> : <span className="text-fg-muted">—</span>,
          }]}
        />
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
