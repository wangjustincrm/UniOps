import {
  DetailList, ErrorMessage, ViewFileButton, formatDate, formatDateTime, formatMoney, Section, StatusCell, RefLink, Cluster,
} from '@/platform-ui'
import { documentFile } from '@/features/operations/operationsApi'
import { invoicePdf, type OrderDetail } from '../ordersApi'
import { useOrderInvoice } from '../model/useOrderInvoice'

/** The order's invoice: status, number, method, total, the file it was sent as; opened on Invoices. */
export function InvoiceTab({ o }: { o: OrderDetail }) {
  const q = useOrderInvoice(o)
  const inv = q.data?.items[0]
  return (
    <Section title="Invoice">
      <DetailList items={[
        ['Invoice status', <StatusCell key="s" value={o.invoice_status} />],
        ['Invoice', inv ? inv.invoice_number : o.has_invoice ? (q.isLoading ? 'Loading…' : '—') : 'Not built yet (built at delivery confirmation)'],
        ['Method', inv?.method ?? null], ['Invoice date', inv ? formatDate(inv.invoice_date) : null],
        ['Total', inv ? formatMoney(inv.total, inv.currency) : null], ['Delivery number', inv?.delivery_number ?? null],
        ['Sent', inv?.sent_at ? `${inv.send_count}× · last ${formatDateTime(inv.sent_at)}` : inv ? 'Not yet' : null],
        ['Problem', inv?.error ?? null],
      ]} />
      {inv && (
        <Cluster gap={2} align="stretch">
          {/* A reference, not an action: the invoice's own tab (its link opens, right-clicks and goes Back as every link). */}
          <RefLink record={{ type: 'sales.invoice', key: inv.id }} className="self-center text-sm">Invoice {inv.invoice_number}</RefLink>
          <ViewFileButton source={invoicePdf(inv.id, inv.invoice_number)}>Invoice PDF</ViewFileButton>
          {inv.document_id != null && (
            <ViewFileButton source={documentFile(inv.document_id, `${inv.invoice_number}-${inv.method}`, `The file sent for ${inv.invoice_number}`)}>
              The file sent ({inv.method === '810_JSON' ? '810' : inv.method})
            </ViewFileButton>
          )}
        </Cluster>
      )}
      <ErrorMessage error={q.error} />
    </Section>
  )
}
