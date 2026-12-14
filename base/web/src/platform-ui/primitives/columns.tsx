import type { ReactNode } from 'react'
import type { ColumnDef } from './DataTable'
import {
  BooleanCell, CountdownCell, DateCell, DurationCell, FileCell, MoneyCell, NumberCell, PlaceCell, ReferenceCell, RefsCell, RelativeCell,
  SiteLink, StackedDateTimeCell, StatusCell, TagsCell, TrackingCell,
} from './cells'
import type { BadgeVariant } from './StatusBadge'
import type { RecordRef } from './cells'
import { onCard } from './columnMeta'
import { PathCell } from './PathCell'
import { fillTemplate, type RowTemplate } from './linkTemplate'

type Key<T> = Extract<keyof T, string>
type Value = string | number | null | undefined

/** Every list column by what it holds, so a kind of value looks the same in every list. A column
 *  with a look of its own stays a plain ColumnDef. `const col = columnsOf<OrderRead>()`. */
export function columnsOf<T>() {
  const read = (row: T, key: Key<T>) => row[key] as unknown
  const text = (key: Key<T>, header: string): ColumnDef<T, unknown> => ({ accessorKey: key, header })
  const cell = (key: Key<T>, header: string, render: (row: T) => ReactNode): ColumnDef<T, unknown> => (
    { accessorKey: key, header, cell: ({ row }) => render(row.original) })
  return {
    text,
    number: (key: Key<T>, header: string, opts?: { unit?: string }) =>
      cell(key, header, (r) => <NumberCell value={read(r, key) as Value} unit={opts?.unit} />),
    money: (key: Key<T>, header: string, opts?: { currency?: Key<T> }) =>
      cell(key, header, (r) => <MoneyCell amount={read(r, key) as Value} currency={opts?.currency ? read(r, opts.currency) as string | null : undefined} />),
    date: (key: Key<T>, header: string) => cell(key, header, (r) => <DateCell value={read(r, key) as string | null} />),
    datetime: (key: Key<T>, header: string) => cell(key, header, (r) => <StackedDateTimeCell value={read(r, key) as string | null} />),
    relative: (key: Key<T>, header: string) => cell(key, header, (r) => <RelativeCell value={read(r, key) as string | null} />),
    countdown: (key: Key<T>, header: string) => cell(key, header, (r) => <CountdownCell value={read(r, key) as string | null} />),
    /** A status: in the card view, the badge at the card's top right. */
    status: (key: Key<T>, header: string, opts?: { tone?: (value: string) => BadgeVariant; colour?: (value: string) => string }) =>
      onCard(cell(key, header, (r) => {
        const v = read(r, key) as string | null
        return <StatusCell value={v} tone={v && opts?.tone ? opts.tone(v) : undefined} className={v && opts?.colour ? opts.colour(v) : undefined} />
      }), 'badge'),
    reference: (key: Key<T>, header: string) => cell(key, header, (r) => <ReferenceCell value={read(r, key) as Value} />),
    /** Another record, by its label (sorted by it), opening that record: e.g. a payment's Order ref. */
    record: (key: Key<T>, header: string, opts: { id: (row: T) => number | null | undefined; onOpen: (id: number, row: T) => void }) =>
      cell(key, header, (r) => {
        const id = opts.id(r)
        const label = read(r, key) as Value
        return id == null || label == null || label === '' ? <span className="text-xs text-neutral-500">—</span>
          : <RefsCell refs={[{ id, label: String(label) }]} onOpen={() => opts.onOpen(id, r)} max={1} />
      }),
    /** A link to a record of the app, by templates of the row's fields: `text` shown (default the column's own field),
     *  `ref` the record type, `key` its key — `col.recordLink('settlement_ref', 'Batch', { ref: 'x.settlement', key:
     *  '{settlement_id}' })`. It is the table's own reference link (RefLink: read permission, right-click, new tab,
     *  Back); an empty key gives the text, never a guessed link. An unknown {field} fails tsc. */
    recordLink: <K extends string, S extends string = never>(key: Key<T>, header: string,
      opts: { ref: string; key: RowTemplate<T, K>; text?: RowTemplate<T, S> }): ColumnDef<T, unknown> => ({
      accessorKey: key, header,
      cell: ({ row }) => fillTemplate(opts.text ?? `{${key}}`, row.original) ?? <span className="text-neutral-500">—</span>,
      meta: { ref: { type: opts.ref, key: (r: T) => fillTemplate(opts.key, r) } },
    }),
    /** A link to another site, by templates of the row's fields: `text` shown (default the column's own field), `href`
     *  its address (each value URL-encoded) — on a host the app allows (allowLinkHosts), in a new browser tab. An empty
     *  field or a host not allowed gives the text. An unknown {field} fails tsc. */
    siteLink: <H extends string, S extends string = never>(key: Key<T>, header: string,
      opts: { href: RowTemplate<T, H>; text?: RowTemplate<T, S> }): ColumnDef<T, unknown> =>
      cell(key, header, (r) => <SiteLink text={fillTemplate(opts.text ?? `{${key}}`, r)} href={fillTemplate(opts.href, r, 'url')} />),
    tracking: (key: Key<T>, header: string, opts?: { url?: Key<T> }) =>
      cell(key, header, (r) => <TrackingCell value={read(r, key) as string | null} url={opts?.url ? read(r, opts.url) as string | null : undefined} />),
    duration: (id: string, header: string, from: Key<T>, to: Key<T>): ColumnDef<T, unknown> => (
      { id, header, enableSorting: false, cell: ({ row }) => <DurationCell from={read(row.original, from) as string | null} to={read(row.original, to) as string | null} /> }),
    file: (key: Key<T>, header: string, opts: { label: (row: T) => string; onDownload: (row: T) => void; onView?: (row: T) => void }) =>
      cell(key, header, (r) => <FileCell name={read(r, key) as string | null} label={opts.label(r)} onDownload={() => opts.onDownload(r)}
        onView={opts.onView && (() => opts.onView!(r))} />),
    bool: (key: Key<T>, header: string) => cell(key, header, (r) => <BooleanCell value={read(r, key) as boolean | null} />),
    tags: (key: Key<T>, header: string) => cell(key, header, (r) => <TagsCell values={read(r, key) as string[] | null} />),
    /** Where the row is filed in a tree, as a path of names ("Retail EDI › Loblaws › … › Pickering"), shortened in the middle. */
    path: (key: Key<T>, header: string) => cell(key, header, (r) => <PathCell value={read(r, key) as string | null} />),
    /** Where an address is (city, province; `withName`: the place's name above, e.g. a DC). Not sortable. */
    place: (id: string, header: string, address: (row: T) => Record<string, unknown> | null | undefined, opts?: { withName?: (row: T) => boolean }):
      ColumnDef<T, unknown> => ({ id, header, enableSorting: false,
        cell: ({ row }) => <PlaceCell address={address(row.original)} withName={opts?.withName?.(row.original)} /> }),
    /** Records the row belongs to, as links: the first few, "+N more" for the rest; with none, why. */
    refs: (id: string, header: string, opts: {
      refs: (row: T) => RecordRef[]; onOpen?: (ref: RecordRef, row: T) => void; render?: (ref: RecordRef, row: T) => ReactNode; total?: (row: T) => number
      empty?: (row: T) => string | null | undefined; max?: number; noun?: string | ((row: T) => string)
    }): ColumnDef<T, unknown> => ({
      id, header, enableSorting: false, cell: ({ row }) => (
        <RefsCell refs={opts.refs(row.original)} total={opts.total?.(row.original)} onOpen={opts.onOpen && ((ref) => opts.onOpen!(ref, row.original))}
          render={opts.render && ((ref) => opts.render!(ref, row.original))}
          empty={opts.empty?.(row.original)} max={opts.max}
          noun={typeof opts.noun === 'function' ? opts.noun(row.original) : opts.noun} />) }),
  }
}
