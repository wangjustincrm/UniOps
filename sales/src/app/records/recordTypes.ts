import type { ColumnRefs, RecordKey } from '@/platform-ui'

// The record types with a page of their own in Sales (user 2026-11-27): the server declares each type (its model's
// class line, sales-api app/platform/records.py; its list's service says it shows it); here, where its page is and the list "← Back to …" falls back
// to when nothing opened it (a typed address, a link from elsewhere).

export interface RecordTypePage {
  /** What one is called ("← Back to Order SMP-1030"). */
  noun: string
  /** The record's address. */
  href: (key: string | number) => string
  /** Its list: where Back goes when no tab opened the record. */
  list: { path: string; title: string }
}

const enc = (k: string | number) => encodeURIComponent(String(k))

export const RECORD_TYPES = {
  'sales.order': { noun: 'Order', href: (id) => `/orders/${enc(id)}`, list: { path: '/orders', title: 'Orders' } },
  'sales.item': { noun: 'Item', href: (code) => `/items/${enc(code)}`, list: { path: '/config/items', title: 'Items' } },
  'sales.lot': { noun: 'Lot', href: (lot) => `/lots/${enc(lot)}`, list: { path: '/lots', title: 'Lots' } },
} satisfies Record<string, RecordTypePage>

/** A record type with a page here: its key is the server's (sales-api app/platform/records.py), never a short name. */
export type RecordTypeKey = keyof typeof RECORD_TYPES

const PAGES: Record<string, RecordTypePage | undefined> = RECORD_TYPES

/** The page of a record type named by any string (a RecordKey's type): undefined when it has none here. */
export const pageOf = (type: string): RecordTypePage | undefined => PAGES[type]

/** The table columns that name a record, by their id — in every table, a list's or a record's own (RefCellsProvider):
 *  the same names the server's guard knows (sales-api tests/test_record_refs.py NAMED). A column opts out with
 *  `meta.ref: false`. */
export const COLUMN_REFS: ColumnRefs = {
  item_code: { type: 'sales.item' },
  lot: { type: 'sales.lot' },
  order_id: { type: 'sales.order' },
  parent_order_id: { type: 'sales.order' },
  order_ref: { type: 'sales.order', key: 'order_id' },
  order_number: { type: 'sales.order', key: 'order_id' },
  parent_reference: { type: 'sales.order', key: 'parent_order_id' },
} satisfies Record<string, { type: RecordTypeKey; key?: string }>

export const hrefOf = (r: RecordKey): string | null => PAGES[r.type]?.href(r.key) ?? null
