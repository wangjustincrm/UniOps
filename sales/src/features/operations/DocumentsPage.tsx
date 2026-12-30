import { useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  ActionButton, ConfirmAction, DetailList, ListPage, LocalTable, RecordSheet, RefLink, RefsCell, Section, StatusCell, formatDateTime, queryKeys, type ColumnDef, type RecordRef, Muted, ViewFileButton, actionDone, businessErrorOf, columnsOf, Text, useActionSends, type ActionDone, type ActionResultRow,
} from '@/platform-ui'
import { documentFile, documentsClient, downloadOriginal, ignoreDocument, readAgain, sendAgain, type DocumentRead } from './operationsApi'
import { EMPTY_TEXT } from '@/features/help/pageHelp'

const colDocumentRead = columnsOf<DocumentRead>()

const status = (d: DocumentRead) => d.processing_status ?? d.file_status

/** A document's order or transfer: a link to its own tab (the app's reference link — right-click, a new tab, Back). */
const orderLink = (r: RecordRef) => <RefLink record={{ type: 'sales.order', key: r.id }}>{r.label}</RefLink>
const transferLink = (r: RecordRef) => <RefLink record={{ type: 'sales.transfer', key: r.id }}>{r.label}</RefLink>

/** Orders first, then a transfer; none: why. */
const belongsTo = (d: DocumentRead) => (d.orders_total || !d.transfers.length ? d.orders : d.transfers)

function useColumns(): ColumnDef<DocumentRead, unknown>[] {
  return useMemo(() => [
    colDocumentRead.datetime('created_at', 'Received'),
    colDocumentRead.text('remote_name', 'File'),
    colDocumentRead.text('kind', 'Kind'),
    { id: 'status', header: 'Status', meta: { card: 'badge', fields: ['processing_status', 'file_status'] }, cell: ({ row }) => <StatusCell value={status(row.original)} /> },
    colDocumentRead.refs('orders', 'Orders', {
      refs: belongsTo, total: (d) => (d.orders_total || d.transfers.length), noun: (d) => (d.orders_total || !d.transfers.length ? 'order' : 'transfer'),
      render: (r, d) => (d.orders_total ? orderLink(r) : transferLink(r)), empty: (d) => d.no_order_reason }),
    colDocumentRead.text('size', 'Bytes'),
    { accessorKey: 'error', header: 'Note', cell: ({ row }) => <Muted className="line-clamp-1">{row.original.error ?? ''}</Muted> },
  ], [])
}

/** The record sheet's tab: every order (and transfer) of the document, each opening its record. */
function BelongsTo({ d }: { d: DocumentRead }) {
  const cols: ColumnDef<RecordRef, unknown>[] = useMemo(() => [
    { id: 'ref', header: 'Order', cell: ({ row }) => <RefsCell refs={[row.original]} render={orderLink} noun="order" /> },
  ], [])
  return (
    <>
      {d.transfers.length > 0 && (
        <Section title="Transfer"><RefsCell refs={d.transfers} render={transferLink} noun="transfer" max={10} /></Section>
      )}
      <Section title={`Orders (${d.orders_total})`}>
        <LocalTable<RecordRef> ariaLabel="Orders of this document" columns={cols} rows={d.orders} rowKey={(r) => r.id} />
        {d.orders_total > d.orders.length && (
          <Muted as="p">The first {d.orders.length} of {d.orders_total}: search Documents by an order's ref to find this file.</Muted>
        )}
      </Section>
    </>
  )
}

const RETRY = 'sales.file.retry'
const RESENDABLE = ['940_EDI', '943_EDI', '810_JSON', 'INVOICE_EMAIL']
const INVOICE_KINDS = ['810_JSON', 'INVOICE_EMAIL']
const ERRORS = {
  'document.not_failed': 'Only a received file that failed can be read again or ignored.',
  'document.not_resendable': 'This kind of file is not sent again from here.',
  'send940.live': 'A 940 for this order is live: replace it from the order.',
  'auth.forbidden': 'You do not have permission for this.',
}

/** What a send came to: queued (its note), or a file that failed its checks (an error, never a success). */
const saidOf = (r: unknown): ActionDone => (r ? actionDone(r as ActionResultRow, 'Queued') : null)

export function DocumentSheet({ d }: { d: DocumentRead }) {
  const st = status(d)
  const qc = useQueryClient()
  const [ignoring, setIgnoring] = useState(false)
  const [resending, setResending] = useState(false)
  const sends = useActionSends(documentsClient, 'send_again')
  const refresh = () => qc.invalidateQueries({ queryKey: queryKeys.list(documentsClient) })
  const stuck = d.direction === 'IN' && (d.processing_status === 'Failed' || (d.processing_status === 'Pending' && d.kind === 'OTHER'))
  return (
    <>
    <ConfirmAction open={ignoring} onOpenChange={setIgnoring} title="Ignore this file?" confirmLabel="Ignore"
      description="It stays stored and is never read; its task is closed." reason={{ label: 'Why' }} errorMessages={ERRORS}
      onConfirm={async (why) => { await ignoreDocument(d.id, why ?? ''); await refresh() }} />
    <ConfirmAction open={resending} onOpenChange={setResending} title="Send this invoice again?" confirmLabel="Send again"
      description="The partner has this invoice: it gets it a second time." reason={{ label: 'Why it is sent again' }} sends={sends} errorMessages={ERRORS}
      done={saidOf} onConfirm={async (why) => { const r = await sendAgain(d.id, why); await refresh(); return r }} />
    <RecordSheet
      title={d.remote_name ?? `Document ${d.id}`}
      subtitle={[`#${d.id}`, d.kind, d.direction === 'IN' ? 'received' : 'sent', d.system].filter(Boolean).join(' · ')}
      badges={<StatusCell value={st} />}
      facts={[
        { label: 'Kind', value: d.kind },
        { label: 'Status', value: st ?? '—', tone: st === 'Failed' ? 'danger' : 'neutral' },
        { label: 'Bytes', value: d.size ?? '—' },
        { label: 'Received', value: formatDateTime(d.created_at) },
        ...(d.ack_status ? [{ label: '997', value: d.ack_status }] : []),
        { label: 'Orders', value: d.orders_total || (d.transfers.length ? d.transfers.map((t) => t.label).join(', ') : 'None'),
          tone: d.orders_total || d.transfers.length ? 'neutral' : 'warning' },
      ]}
      actions={d.has_content ? (
        <>
          {d.content_readable !== false && <>
            <ViewFileButton source={documentFile(d.id, d.remote_name ?? `document-${d.id}`, `${d.kind}: ${d.remote_name ?? d.id}`)}>View</ViewFileButton>
            <ActionButton size="sm" variant="secondary" onAction={() => downloadOriginal(d)}>Download original</ActionButton>
          </>}
          {stuck && <ActionButton size="sm" permission={RETRY} errorMessages={ERRORS} done="Read again: the next pass reads it"
            onAction={async () => { await readAgain(d.id); await refresh() }}>Read again</ActionButton>}
          {stuck && <ActionButton size="sm" variant="secondary" permission={RETRY} onAction={() => setIgnoring(true)}>Ignore</ActionButton>}
          {d.direction === 'OUT' && RESENDABLE.includes(d.kind) && <ActionButton size="sm" variant="secondary" permission={RETRY}
            errorMessages={ERRORS} sends={sends} done={saidOf} onAction={async () => {
              if (INVOICE_KINDS.includes(d.kind) && d.file_status === 'Sent') { setResending(true); return null }
              try { const r = await sendAgain(d.id); await refresh(); return r } catch (e) {
                // This file did not go, but its invoice did before: the server asks why.
                if (businessErrorOf(e)?.code === 'invoice.resend_reason') { setResending(true); return null }
                throw e
              }
            }}>
            Send again</ActionButton>}
        </>
      ) : undefined}
      tabs={[{ id: 'overview', label: 'Overview', tone: d.error ? 'warning' : undefined, render: () => (
        <Section title="File">
      <DetailList items={[
        ['Direction / origin', `${d.direction} · ${d.origin}`], ['System', d.system], ['Kind', d.kind],
        ['Status', <StatusCell key="s" value={status(d)} />], ['File', <Text key="f" wrap="break">{d.remote_name}</Text>],
        ['Bytes', d.size], ['Remote modified', formatDateTime(d.remote_mtime)],
        ['Received', `${formatDateTime(d.created_at)} · ${d.created_by_name}`], ['SHA-256', <Text key="h" wrap="break">{d.sha256}</Text>],
        ['ISA13 / GS06 / ST02', [d.isa13, d.gs06, d.st02].filter(Boolean).join(' / ') || null], ['Note', d.error],
        ...(d.no_order_reason ? [['No order', d.no_order_reason] as [string, string]] : []),
      ]} />
      {!d.has_content && <Muted as="p">This record keeps no bytes of its own (see the note).</Muted>}
      {d.has_content && d.content_readable === false && (
        <Muted as="p">Its content needs the Customers permission: it carries buyers&apos; emails, phones and addresses.</Muted>)}
        </Section>
      ) }, ...(d.orders_total || d.transfers.length ? [{
        id: 'orders', label: 'Orders', count: d.orders_total || d.transfers.length, render: () => <BelongsTo d={d} />,
      }] : []), ...(d.shipments_without_order > 0 ? [{
        id: 'no-order', label: 'No order', tone: 'warning' as const, render: () => (
          <Muted as="p">{d.shipments_without_order} shipment(s) in this 945 match no order in Sales. The rows are kept with the file;
            find the order (its number in the 945) or tell the warehouse.</Muted>),
      }] : [])]}
    />
    </>
  )
}

/** Operations → Documents: every file read or written, its original bytes kept (FR-OB-05). */
export default function DocumentsPage() {
  const columns = useColumns()
  return (
    <ListPage<DocumentRead>
      resource={documentsClient}
      title="Documents"
      
      columns={columns}
      emptyTitle="No documents yet"
      emptyText={EMPTY_TEXT.documents}
      renderDetail={(d) => <DocumentSheet d={d} />}
    />
  )
}
