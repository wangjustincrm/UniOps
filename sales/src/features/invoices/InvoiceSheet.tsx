import { orderMoved, readMoved } from '@/features/common/moved'
import { factTone } from '@/features/common/statusTones'
import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { z } from 'zod'
import { ActionButton, ConfirmAction, DetailList, LocalTable, MasterDetailForm, MoneyCell, RecordSheet, Section, StatusCell, formatDate, formatDateTime, formatMoney, numberColumn, queryKeys, readColumn, textColumn, type ColumnDef, type EditableColumn, type FieldSpec, type RecordTab, compareRecord, useActionSends, useRefresh, Callout, useRecord, Text, versionOf } from '@/platform-ui'
import { editInvoice, fetchInvoice, invoicesClient, releaseInvoice, sendInvoice, sendInvoiceAgain, type InvoiceDetail, type InvoiceRead } from './invoicesApi'
import { RecordActivity } from '@/features/common/RecordActivity'
import { partnerLabel } from '@/features/common/labels'
import type { RecordTypeKey } from '@/app/records/recordTypes'

const MANAGE = 'sales.invoice.manage'
const errorMessages: Record<string, string> = {
  'invoice.not_sendable': 'The invoice cannot be sent in its current status.',
  'invoice.not_editable': 'The invoice cannot be edited in its current status.',
  'entity.stale': 'The invoice changed since you opened it: it is read again here. Look, then decide again.',
  'invoice.already_sent': 'The invoice is sent already. Send it again only on purpose, saying why.',
  'auth.forbidden': 'You do not have permission to manage invoices.',
  'invoice.reason_required': 'An invoice price changed: give the reason for the price change.',
}
type EditLine = { id: number; line_no: number; item: string; item_code: string | null; amount: string; qty: string; unit_price: string; was: string; po_price: string | null }

// Prices compare as numbers ("48.50000" is 48.5).
const differs = (a: string | null | undefined, b: string | null | undefined) =>
  a != null && b != null && a.trim() !== '' && Number(a) !== Number(b)

/** The PO's price beside the invoice's, marked when they differ. */
function PriceVsPo({ price, po, currency }: { price: string; po: string | null; currency: string }) {
  if (!differs(price, po)) return null
  const d = Number(price) - Number(po)
  return <Text tone="warning" size="xs" weight="medium" className="ml-1">{d > 0 ? '+' : ''}{formatMoney(d.toFixed(2), currency)} vs PO</Text>
}

const editColumns = (currency: string): EditableColumn<EditLine>[] => [
  readColumn<EditLine>('line_no', '#', (l) => l.line_no),
  readColumn<EditLine>('item_code', 'Item', (l) => l.item),  // a link to the item (its code), shown with the buyer part
  numberColumn<EditLine>('qty', 'Qty (CA)', { label: (l) => `Quantity line ${l.line_no}`, get: (l) => l.qty, set: (v) => ({ qty: v }), min: 0, className: 'w-20' }),
  readColumn<EditLine>('po_price', 'PO price', (l) => (l.po_price == null ? '—' : formatMoney(l.po_price, currency))),
  textColumn<EditLine>('unit_price', 'Invoice price', { label: (l) => `Unit price line ${l.line_no}`, get: (l) => l.unit_price, set: (v) => ({ unit_price: v }) }),
  readColumn<EditLine>('vs', '', (l) => <PriceVsPo price={l.unit_price} po={l.po_price} currency={currency} />),
  readColumn<EditLine>('amount', 'Amount', (l) => formatMoney(l.amount, currency)),
]

function lineProblem(l: EditLine): string | null {
  if (!Number.isInteger(Number(l.qty)) || Number(l.qty) < 0) return 'a whole number of cases, 0 or more'
  if (l.unit_price.trim() === '' || Number.isNaN(Number(l.unit_price)) || Number(l.unit_price) < 0) return 'a price of 0 or more'
  return null
}

const editSchema = z.object({
  invoice_date: z.string().min(1, 'Required'),
  delivery_number: z.string().trim().max(50, 'At most 50 characters').nullable().optional(),
  reason: z.string().trim().max(500).nullable().optional(),
})
const editFields: FieldSpec[] = [
  { name: 'invoice_date', label: 'Delivery date (the invoice date)', type: 'date', required: true },
  { name: 'delivery_number', label: 'Delivery number', hint: "The retailer's proof-of-delivery or receiving number. On the invoice PDF (the 810 has no field for it)." },
  { name: 'reason', label: 'Reason for a price change', type: 'textarea', hint: 'Needed when an invoice price changes; kept in the history.' },
]

const lineColumns = (currency: string): ColumnDef<InvoiceDetail['lines'][number], unknown>[] => [
  { accessorKey: 'line_no', header: '#' },
  { id: 'item', header: 'Item', meta: { ref: { type: 'sales.item' satisfies RecordTypeKey, key: 'item_code' } }, cell: ({ row: { original: l } }) => `${l.item_code ?? ''}${l.buyer_part ? ` (${l.buyer_part})` : ''}` },
  { accessorKey: 'qty', header: 'Qty (CA)' },
  { accessorKey: 'po_price', header: 'PO price', cell: ({ row }) => (row.original.po_price == null ? '—'
    : <MoneyCell amount={row.original.po_price} currency={currency} />) },
  { accessorKey: 'unit_price', header: 'Invoice price', cell: ({ row: { original: l } }) => (
    <span className={differs(l.unit_price, l.po_price) ? 'rounded bg-warning-50 px-1' : ''}>
      <MoneyCell amount={l.unit_price} currency={currency} /><PriceVsPo price={l.unit_price} po={l.po_price} currency={currency} />
    </span>
  ) },
  { accessorKey: 'amount', header: 'Amount', cell: ({ row }) => <MoneyCell amount={row.original.amount} currency={currency} /> },
]

/** FR-OB-35: quantities, unit prices and the date — the standard form, in the sheet. */
function InvoiceForm({ inv, onSaved, onCancel }: { inv: InvoiceDetail; onSaved: (d: InvoiceDetail) => void; onCancel: () => void }) {
  return (
    <MasterDetailForm<EditLine>
      schema={editSchema} fields={editFields}
      defaultValues={{ invoice_date: inv.invoice_date, delivery_number: inv.delivery_number ?? '', reason: '' }}
      lines={{ label: 'Invoice lines', columns: editColumns(inv.currency), rowKey: (l) => l.id, problem: lineProblem, minRows: 0,
        initial: inv.lines.map((l) => ({ id: l.id, line_no: l.line_no, item: `${l.item_code ?? ''}${l.buyer_part ? ` (${l.buyer_part})` : ''}`, item_code: l.item_code,
          amount: l.amount, qty: String(l.qty), unit_price: String(Number(l.unit_price)), was: String(Number(l.unit_price)),
          po_price: l.po_price })) }}
      // A changed price needs its reason (the server refuses it without one).
      blocked={({ values, lines }) => (lines.some((l) => differs(l.unit_price, l.was)) && String(values.reason ?? '').trim().length < 3
        ? 'An invoice price changed: give the reason for the price change.' : null)}
      submitLabel="Save changes" errorMessages={errorMessages} onCancel={onCancel}
      version={inv.version}
      onSubmit={async (v, lines, edit) => onSaved(await editInvoice(inv.id, versionOf(edit), {
        invoice_date: String(v.invoice_date), delivery_number: (v.delivery_number as string | null) ?? null,
        reason: (v.reason as string | null) ?? null,
        lines: lines.map((l) => ({ id: l.id, qty: Number(l.qty), unit_price: l.unit_price })) }))}
    />
  )
}

export function InvoiceSheet({ row }: { row: InvoiceRead }) {
  const id = row.id
  const qc = useQueryClient()
  const q = useRecord(invoicesClient, id, fetchInvoice, { errors: 'inline' })
  const sheetRefresh = useRefresh(q, { queryKey: queryKeys.detail(invoicesClient, id), compare: compareRecord, noChange: 'Up to date', auto: 'follow' })
  const [editing, setEditing] = useState(false)
  const [releasing, setReleasing] = useState(false)
  const [resending, setResending] = useState(false)
  const sends = useActionSends(invoicesClient, 'send')
  const againSends = useActionSends(invoicesClient, 'send_again')
  const refresh = async () => {
    await readMoved(qc, row.order_id)
  }
  const inv = q.data
  const reread = orderMoved(row.order_id)
  const sendable = inv && (inv.status === 'Ready' || inv.status === 'Failed' || inv.status === 'Sent')
  const tabs: RecordTab[] = !inv ? [] : editing ? [{
    id: 'edit', label: 'Edit invoice', render: () => (
      <InvoiceForm inv={inv} onCancel={() => setEditing(false)}
        onSaved={async (d) => { qc.setQueryData(queryKeys.detail(invoicesClient, id), d); setEditing(false); await refresh() }} />),
  }] : [
    { id: 'overview', label: 'Overview', tone: inv.status === 'Blocked' || inv.error ? 'warning' : undefined, render: () => (
      <>
        {inv.status === 'Blocked' && (
          <Callout label="On hold">On hold: see the task for why. Release it once decided.</Callout>
        )}
        <Section title="Invoice">
          <DetailList items={[
            ['Order ref', inv.order_ref], ['Internal no.', inv.order_number == null ? null : String(inv.order_number)], ['PO', inv.po],
            ['Partner', partnerLabel(inv.partner_name, inv.partner_code)],
            ['Delivery number', inv.delivery_number],
            ['Method', inv.method], ['Delivery confirmed (the invoice date)', inv.confirmed_date ? formatDate(inv.confirmed_date) : null],
            ['Invoice date', formatDate(inv.invoice_date)], ['Terms', inv.payment_terms],
            ['Sent', inv.sent_at ? `${inv.send_count}× · last ${formatDateTime(inv.sent_at)}` : null], ['Problem', inv.error],
          ]} />
        </Section>
      </>
    ) },
    { id: 'lines', label: 'Lines', count: inv.lines.length, render: () => (
      <LocalTable ariaLabel="Invoice lines" columns={lineColumns(inv.currency)} rows={inv.lines} rowKey={(l) => l.id}
        footer={[null, null, null, null, 'Total', formatMoney(inv.total, inv.currency)]} />
    ) },
    { id: 'activity', label: 'Activity', count: inv.timeline.length, empty: inv.timeline.length === 0 && 'Nothing recorded yet',
      render: () => <RecordActivity entries={inv.timeline} /> },
  ]
  return (
    <>
      <RecordSheet
        title={inv?.invoice_number ?? row.invoice_number}
        subtitle={[row.order_ref, row.order_number != null && `internal no. ${row.order_number}`,
          partnerLabel(row.partner_name, row.partner_code)].filter(Boolean).join(' · ')}
        badges={<StatusCell value={inv?.status ?? row.status} />}
        loading={q.isLoading} error={q.error} errorMessages={errorMessages}
        refresh={sheetRefresh}
        facts={inv ? [
          { label: 'Total', value: formatMoney(inv.total, inv.currency), hint: inv.currency },
          { label: 'Status', value: inv.status ?? '—', tone: factTone(inv.status) },
          { label: 'Method', value: inv.method },
          { label: 'Invoice date', value: formatDate(inv.invoice_date) },
          { label: 'Delivery no.', value: inv.delivery_number ?? '—' },
          { label: 'Sent', value: inv.sent_at ? `${inv.send_count}×` : 'Not yet', hint: inv.sent_at ? formatDateTime(inv.sent_at) : undefined },
        ] : undefined}
        actions={inv && !editing ? (
          <>
            {sendable && (inv.status === 'Sent' ? (
              <ActionButton size="sm" permission={MANAGE} onAction={() => setResending(true)}>Send again</ActionButton>
            ) : (
              <ActionButton size="sm" permission={MANAGE} errorMessages={errorMessages} done={`Invoice ${inv.invoice_number} queued to send`}
                invalidates={reread} sends={sends} onAction={() => sendInvoice(id, inv.version)}>Send</ActionButton>
            ))}
            {['Ready', 'Failed', 'Sent', 'Blocked'].includes(inv.status ?? '') && (
              <ActionButton size="sm" variant="secondary" permission={MANAGE} onAction={() => setEditing(true)}>Edit invoice</ActionButton>
            )}
            {inv.status === 'Blocked' && (
              <ActionButton size="sm" permission={MANAGE} onAction={() => setReleasing(true)}>Release</ActionButton>
            )}
          </>
        ) : undefined}
        tabs={tabs}
      />
      {inv && (
        <ConfirmAction open={resending} onOpenChange={setResending} title={`Send invoice ${inv.invoice_number} again?`}
          description={`The partner has this invoice (sent ${inv.send_count}×): it gets it a second time.`} confirmLabel="Send again"
          reason={{ label: 'Why it is sent again' }} sends={againSends} record={inv} errorMessages={errorMessages} invalidates={reread}
          done={`Invoice ${inv.invoice_number} queued to send again`} onConfirm={(why) => sendInvoiceAgain(id, inv.version, why)} />
      )}
      {inv && (
        <ConfirmAction open={releasing} onOpenChange={setReleasing} title={`Release invoice ${inv.invoice_number}?`}
          description="It goes back to Ready, to be sent." confirmLabel="Release" reason={{ label: 'Why it can go ahead' }}
          errorMessages={errorMessages} onConfirm={async (why) => { await releaseInvoice(inv.order_id, inv.order_version ?? 0, why); await refresh() }} />
      )}
    </>
  )
}
