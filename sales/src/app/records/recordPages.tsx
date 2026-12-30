/* eslint-disable react-refresh/only-export-components -- a declaration module: it builds the record pages' components
   (sheetOf, the route element) next to their declarations; hot reload of these few is not worth a second file. */
import type { ComponentType, ReactNode } from 'react'
import { useParams } from 'react-router-dom'
import type { RouteDef } from '@uniops/shell'
import { RecordSheet, useRecord, useRecordList, type Page, type QuerySpec } from '@/platform-ui'
import { OrderSheet } from '@/features/orders/OrderDetailView'
import { fetchOrder, ordersClient } from '@/features/orders/ordersApi'
import { orderName } from '@/features/orders/orderActions'
import { itemsClient } from '@/features/configuration/items/itemsApi'
import { ItemRecord } from '@/features/configuration/items/ItemRecord'
import { invoicesClient } from '@/features/invoices/invoicesApi'
import { InvoiceSheet } from '@/features/invoices/InvoiceSheet'
import { transfersClient } from '@/features/transfers/transfersApi'
import { TransferSheet } from '@/features/transfers/TransferSheet'
import { documentsClient } from '@/features/operations/operationsApi'
import { DocumentSheet } from '@/features/operations/DocumentsPage'
import { settlementsClient } from '@/features/settlements/settlementsApi'
import { SettlementDetail } from '@/features/settlements/SettlementsPage'
import { customersClient, fetchCustomer } from '@/features/customers/customersApi'
import { CustomerRecord } from '@/features/customers/CustomerRecord'
import LotRecordPage from './LotRecordPage'
import { RecordRoute } from './RecordRoute'
import { Permitted } from '@/app/Permitted'
import { PARENT, SETTLE } from '@/hooks/usePermissions'

// The records with a page of their own (the user, 2026-12-01: "a feature, not a different implementation for each
// table and record"). ONE declaration per record type, here; everything else is derived from it: its route and record
// tab (title, icon, one tab per record), its address for every link (RECORD_TYPES.href), "← Back to" its list, and its
// page — the list's own record view (its sheet) inside the tab. A type that needs more than its sheet (a lot's recall)
// says so with `view`, an option of the same declaration. The server says which types exist and who may read them
// (sales-api app/platform/records.py; tests/test_record_refs.py checks every listed type is declared here).

/** What a record page shows, given the record's key from its address and its list (for "← Back to"). */
export type RecordView = ComponentType<{ recordKey: string; list: { path: string; title: string } }>

export interface RecordPageDecl<K extends string = string> {
  /** The server's record type key (never a short name). */
  type: K
  /** What one is called: "← Back to Order SMP-1030". */
  noun: string
  /** Its address, with the key as its one parameter: '/orders/:id'. */
  path: string
  /** Its tab's icon (a lucide name, as the shell's tabs). */
  icon: string
  /** Its list: where Back goes when no tab opened the record. */
  list: { path: string; title: string }
  /** Its tab's title before the record is read (from the key). */
  tabTitle: (key: string) => string
  /** Its page: `sheetOf(…)` (its list's record view) or a view of its own. */
  view: RecordView
  /** Who may open it (the server's record type `read`; sales.read when not said): the route answers "not permitted"
   *  without it (Permitted). An Item's and a Document's page stay on sales.read though their lists are the technical
   *  pages' (user 2026-12-23): every order links to them. */
  perm?: string
}

const declare = <const K extends string>(d: RecordPageDecl<K>) => d

/** The page is the list's record view: read the record by its key (`read`), title it, and draw the sheet in the tab. */
export function sheetOf<R>(read: (key: string) => { data?: R; error?: unknown; missing?: boolean }, title: (r: R) => string,
  sheet: (r: R, close: () => void) => ReactNode, loadingTitle: (key: string) => string): RecordView {
  return function RecordSheetPage({ recordKey, list }) {
    const q = read(recordKey)
    const error = q.error ?? (q.missing ? new Error(`Not found: ${recordKey}`) : null)
    return (
      <RecordRoute list={list} title={q.data ? title(q.data) : undefined}>
        {(close) => (q.data
          ? sheet(q.data, close)
          : <RecordSheet title={loadingTitle(recordKey)} loading={!error} error={error as Error | null} tabs={[]} />)}
      </RecordRoute>
    )
  }
}

/** Read one record by its id (its client's own read). */
export const byId = <R,>(resource: { basePath: string }, fetch: (id: number) => Promise<R>) =>
  function useById(key: string) {
    const q = useRecord(resource, Number(key), fetch, { errors: 'inline' })
    return { data: q.data, error: q.error ?? undefined }
  }

/** Read one record as its list's row whose `field` equals the key (a list without a read of one). */
export const byListField = <R,>(resource: { basePath: string; list: (spec: QuerySpec) => Promise<Page<R>> }, field: string) =>
  function useByListField(key: string) {
    const q = useRecordList(resource, { page: 1, pageSize: 1, filters: [{ field, op: 'eq', value: key }] }, { errors: 'inline' })
    const row = q.data?.items[0]
    return { data: row, error: q.error ?? undefined, missing: !!q.data && !row }
  }

export const RECORD_PAGES = [
  declare({
    type: 'sales.order', noun: 'Order', path: '/orders/:id', icon: 'ShoppingCart', list: { path: '/orders', title: 'Orders' },
    tabTitle: (id) => `Order #${id}`,
    view: sheetOf(byId(ordersClient, fetchOrder), orderName, (o, close) => <OrderSheet o={o} close={close} />, (id) => `Order #${id}`),
  }),
  declare({
    type: 'sales.item', noun: 'Item', path: '/items/:code', icon: 'Package', list: { path: '/config/items', title: 'Items' },
    tabTitle: (code) => code,
    view: sheetOf(byListField(itemsClient, 'item_code'), (i) => i.item_code, (i, close) => <ItemRecord row={i} close={close} />, (code) => code),
  }),
  declare({
    type: 'sales.lot', noun: 'Lot', path: '/lots/:lot', icon: 'Boxes', list: { path: '/lots', title: 'Lots' },
    tabTitle: (lot) => `Lot ${lot}`,
    view: LotRecordPage,  // more than its sheet: the recall page (customers, its 945 rows, its stock card)
  }),
  declare({
    type: 'sales.invoice', noun: 'Invoice', path: '/invoices/:id', icon: 'Receipt', list: { path: '/invoices', title: 'Invoices' },
    tabTitle: (id) => `Invoice #${id}`,
    view: sheetOf(byListField(invoicesClient, 'id'), (i) => `Invoice ${i.invoice_number}`, (i) => <InvoiceSheet row={i} />, (id) => `Invoice #${id}`),
  }),
  declare({
    type: 'sales.transfer', noun: 'Transfer', path: '/transfers/:id', icon: 'ArrowLeftRight', list: { path: '/transfers', title: 'Transfers' },
    tabTitle: (id) => `Transfer #${id}`,
    view: sheetOf(byListField(transfersClient, 'id'), (t) => `Transfer ${t.transfer_number}`, (t) => <TransferSheet row={t} />, (id) => `Transfer #${id}`),
  }),
  declare({
    type: 'sales.document', noun: 'Document', path: '/documents/:id', icon: 'FileText', list: { path: '/documents', title: 'Documents' },
    tabTitle: (id) => `Document #${id}`,
    view: sheetOf(byListField(documentsClient, 'id'), (d) => d.remote_name ?? `Document #${d.id}`, (d) => <DocumentSheet d={d} />, (id) => `Document #${id}`),
  }),
  declare({
    // A deposit a gateway paid out (item 41): its figures and its payments, in its own tab.
    type: 'sales.gateway_settlement', noun: 'Settlement', path: '/settlements/:id', icon: 'Landmark', list: { path: '/settlements', title: 'Settlements' },
    perm: SETTLE,  // Finance's (user 2026-12-23)
    tabTitle: (id) => `Settlement ${id}`,
    view: sheetOf(byListField(settlementsClient, 'id'), (s) => `Settlement ${s.id}`, (s) => <SettlementDetail s={s} />, (id) => `Settlement ${id}`),
  }),
  declare({
    // An online buyer (sales.customer.read: personal data; the server refuses the read to anyone else).
    type: 'sales.customer', noun: 'Customer', path: '/customers/:id', icon: 'Users', list: { path: '/customers', title: 'Customers' },
    perm: 'sales.customer.read',
    tabTitle: (id) => `Customer #${id}`,
    view: sheetOf(byId(customersClient, fetchCustomer), (c) => c.name ?? c.email, (c) => <CustomerRecord row={c} />, (id) => `Customer #${id}`),
  }),
] as const

const paramOf = (path: string) => path.slice(path.lastIndexOf(':') + 1)

/** A record's address: its declared path with the key (URL-encoded) in place of its parameter. */
export const addressOf = (d: Pick<RecordPageDecl, 'path'>, key: string | number) =>
  d.path.replace(`:${paramOf(d.path)}`, encodeURIComponent(String(key)))

function RecordPageRoute({ d }: { d: RecordPageDecl }) {
  const key = useParams()[paramOf(d.path)] ?? ''
  const View = d.view
  return <View key={key} recordKey={key} list={d.list} />
}

/** Every record's route: its own tab, one per record (keyStrategy 'param'). */
export const recordRoutes: RouteDef[] = RECORD_PAGES.map((d) => ({
  path: d.path,
  element: <Permitted perm={(d as RecordPageDecl).perm ?? PARENT}><RecordPageRoute d={d} /></Permitted>,
  tab: { title: (p: Record<string, string>) => d.tabTitle(p[paramOf(d.path)] ?? ''), icon: d.icon, keyStrategy: 'param', paramName: paramOf(d.path) },
}))
