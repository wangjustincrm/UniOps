import { useMemo, useState, type ReactNode } from 'react'
import {
  BooleanCell, CountdownCell, DateCell, DateTimeCell, MoneyCell, NumberCell, PathCell, PlaceCell, RecordNavContext, RefLink, RefsCell,
  RelativeCell, StackedDateTimeCell, Stack, StatusCell, TagsCell, Text, TrackingLink, type RecordNav, type RecordRef,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

// Each cell with several values side by side, the empty one (null) included: what a list column or a record's
// value shows for each.

/** One value per row: what it is given, and how the cell shows it. */
function Examples({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <div className="grid grid-cols-[minmax(10rem,max-content)_1fr] items-center gap-x-6 gap-y-2 text-sm">
      {rows.map(([given, cell], i) => (
        <div key={i} className="contents">
          <span className="font-mono text-xs text-neutral-500">{given}</span>
          <span>{cell}</span>
        </div>
      ))}
    </div>
  )
}

const HOUR = 3_600_000
/** Moments around now, fixed when the sample first renders (an ISO with a zone, as the server sends). */
function useMoments() {
  const [now] = useState(() => Date.now())
  return useMemo(() => ({
    in2h: new Date(now + 2 * HOUR + 33 * 60_000).toISOString(),
    in3d: new Date(now + 3 * 24 * HOUR).toISOString(),
    ago45m: new Date(now - 45 * 60_000).toISOString(),
    ago3d: new Date(now - 3 * 24 * HOUR).toISOString(),
    late2h: new Date(now - 2 * HOUR).toISOString(),
  }), [now])
}

function TimeCells({ cell }: { cell: 'relative' | 'countdown' }) {
  const m = useMoments()
  const Cell = cell === 'relative' ? RelativeCell : CountdownCell
  const rows: [string, string | null][] = cell === 'relative'
    ? [['45 minutes ago', m.ago45m], ['3 days ago', m.ago3d], ['in 3 days', m.in3d], ['null', null]]
    : [['due in 2h 33m', m.in2h], ['due in 3 days', m.in3d], ['was due 2h ago', m.late2h], ['null', null]]
  return <Examples rows={rows.map(([given, v]) => [given, <Cell value={v} />])} />
}

const ORDERS: RecordRef[] = [
  { id: 1030, label: 'SO-1030' }, { id: 1031, label: 'SO-1031' }, { id: 1044, label: 'SO-1044' }, { id: 1052, label: 'SO-1052' },
]

function RefsSample() {
  const [opened, setOpened] = useState<string | null>(null)
  const open = (r: RecordRef) => setOpened(`Would open ${r.label}`)
  return (
    <Stack gap={2}>
      <Examples rows={[
        ['1 order', <RefsCell refs={ORDERS.slice(0, 1)} onOpen={open} noun="order" />],
        ['4 orders (max 2)', <RefsCell refs={ORDERS} onOpen={open} noun="order" />],
        ['4 sent of 9 in all', <RefsCell refs={ORDERS} total={9} onOpen={open} noun="order" />],
        ['none, empty="Not invoiced yet"', <RefsCell refs={[]} empty="Not invoiced yet" noun="order" />],
        ['none', <RefsCell refs={[]} noun="order" />],
      ]} />
      {opened && <Text size="sm" tone="muted">{opened}</Text>}
    </Stack>
  )
}

/** A stand-in for the app's record navigation: addresses in this page, and "open" only says what it would open. */
function useDemoNav(onOpen: (text: string) => void): RecordNav {
  return useMemo<RecordNav>(() => ({
    href: (r) => (r.type === 'contact' || r.type === 'order' ? `#/gallery/${r.type}/${r.key}` : null),
    open: (r) => onOpen(`Would open the ${r.type} ${String(r.key)} in its own tab`),
    isOpen: () => false,
    subscribe: () => () => {},
  }), [onOpen])
}

function RefLinkSample() {
  const [opened, setOpened] = useState<string | null>(null)
  const nav = useDemoNav(setOpened)
  return (
    <RecordNavContext.Provider value={nav}>
      <Stack gap={2}>
        <Examples rows={[
          ['order SO-1030', <RefLink record={{ type: 'order', key: 1030 }}>SO-1030</RefLink>],
          ['contact 214', <RefLink record={{ type: 'contact', key: 214 }}>Dana Whitfield</RefLink>],
          ['readable=false', <RefLink record={{ type: 'contact', key: 215 }} readable={false}>Sam Ortega (no access: text only)</RefLink>],
          ['type with no page here', <RefLink record={{ type: 'carrier', key: 'UPS' }}>UPS (text only)</RefLink>],
        ]} />
        <Text size="sm" tone="muted">{opened ?? 'Click a link (right-click for its menu).'}</Text>
      </Stack>
    </RecordNavContext.Provider>
  )
}

export const cells: GallerySection = {
  id: 'cells',
  title: 'Values in lists and records',
  intro: 'One way to show each kind of value (a date, an amount, a status, a link to another record) in a list column '
    + 'and in a record. An empty value is a dash or an empty cell, never "null".',
  shows: [
    'BooleanCell', 'CountdownCell', 'DateCell', 'DateTimeCell', 'StackedDateTimeCell', 'RelativeCell', 'MoneyCell', 'NumberCell',
    'PlaceCell', 'RefsCell', 'StatusCell', 'TagsCell', 'PathCell', 'RefLink', 'TrackingLink',
  ],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="BooleanCell" use="A yes/no column (tax exempt, active); empty when unknown">
        <Examples rows={[['true', <BooleanCell value />], ['false', <BooleanCell value={false} />], ['null (empty cell)', <BooleanCell value={null} />]]} />
      </Sample>
      <Sample name="CountdownCell" use="A deadline still to come (ship by, reply due); red once it has passed">
        <TimeCells cell="countdown" />
      </Sample>
      <Sample name="DateCell" use='A date-only value (an invoice date), from its "YYYY-MM-DD" string'>
        <Examples rows={[['"2026-12-15"', <DateCell value="2026-12-15" />], ['"2027-01-01"', <DateCell value="2027-01-01" />], ['null', <DateCell value={null} />]]} />
      </Sample>
      <Sample name="DateTimeCell" use="A moment (created, sent) on one line, in the viewer's local time">
        <Examples rows={[
          ['"2026-12-14T15:42:00Z"', <DateTimeCell value="2026-12-14T15:42:00Z" />],
          ['"2026-11-30T23:05:00-05:00"', <DateTimeCell value="2026-11-30T23:05:00-05:00" />],
          ['"2026-12-15" (date only)', <DateTimeCell value="2026-12-15" />],
          ['null', <DateTimeCell value={null} />],
        ]} />
      </Sample>
      <Sample name="StackedDateTimeCell" use="A moment in a narrow column: the day, the time under it">
        <Examples rows={[
          ['"2026-12-14T15:42:00Z"', <StackedDateTimeCell value="2026-12-14T15:42:00Z" />],
          ['"2026-12-15" (date only)', <StackedDateTimeCell value="2026-12-15" />],
          ['null', <StackedDateTimeCell value={null} />],
        ]} />
      </Sample>
      <Sample name="RelativeCell" use='How long ago or until ("3d ago"): last contacted, last sync'>
        <TimeCells cell="relative" />
      </Sample>
      <Sample name="MoneyCell" use="An amount with its currency (order total, balance due)">
        <Examples rows={[
          ['"1249.5" CAD', <MoneyCell amount="1249.5" currency="CAD" />],
          ['18250 USD', <MoneyCell amount={18250} currency="USD" />],
          ['"-75.00" CAD (a credit)', <MoneyCell amount="-75.00" currency="CAD" />],
          ['null', <MoneyCell amount={null} currency="CAD" />],
        ]} />
      </Sample>
      <Sample name="NumberCell" use="A quantity or count, with its unit when it has one">
        <Examples rows={[
          ['1200 EA', <NumberCell value={1200} unit="EA" />],
          ['"36.75" KG', <NumberCell value="36.75" unit="KG" />],
          ['14', <NumberCell value={14} />],
          ['null', <NumberCell value={null} unit="EA" />],
        ]} />
      </Sample>
      <Sample name="PlaceCell" use='Where an address is, in a list: "City, PR"; withName adds the place (a DC)'>
        <Examples rows={[
          ['Toronto, ON', <PlaceCell address={{ city: 'Toronto', province_code: 'ON', zip: 'M5V 2T6' }} />],
          ['withName', <PlaceCell withName address={{ name: 'Bluebird Grocers DC', city: 'Montreal', province_code: 'QC' }} />],
          ['null', <PlaceCell address={null} />],
        ]} />
      </Sample>
      <Sample name="RefsCell" use="Several records a row points at (a contact's orders); +N more opens the rest">
        <RefsSample />
      </Sample>
      <Sample name="StatusCell" use="A status as a coloured badge (order, invoice, shipment)">
        <Examples rows={[
          ['"Open"', <StatusCell value="Open" />],
          ['"Shipped"', <StatusCell value="Shipped" />],
          ['"On hold"', <StatusCell value="On hold" />],
          ['"Payment failed"', <StatusCell value="Payment failed" />],
          ['"Draft", tone="info"', <StatusCell value="Draft" tone="info" />],
          ['null', <StatusCell value={null} />],
        ]} />
      </Sample>
      <Sample name="TagsCell" use="Several short labels on a row (a customer's tags)">
        <Examples rows={[
          ['["Wholesale", "Net 30", "EDI"]', <TagsCell values={['Wholesale', 'Net 30', 'EDI']} />],
          ['["Retail", null]', <TagsCell values={['Retail', null]} />],
          ['[] / null', <TagsCell values={null} />],
        ]} />
      </Sample>
      <Sample name="PathCell" use="Where something is filed in a tree (a customer group), shortened in the middle">
        <Examples rows={[
          ['"Retail › Ontario › Toronto"', <PathCell value="Retail › Ontario › Toronto" />],
          ['6 parts, max 4', <PathCell value={['Wholesale', 'Canada', 'Quebec', 'Montreal', 'Bluebird Grocers', 'DC 2']} />],
          ['null (empty cell)', <PathCell value={null} />],
        ]} />
      </Sample>
      <Sample name="RefLink" use="A reference to another record: a real link that opens its tab, with a right-click menu">
        <RefLinkSample />
      </Sample>
      <Sample name="TrackingLink" use="A shipment's tracking number to copy, with the carrier's tracking page when known">
        <Examples rows={[
          ['with carrier link', <TrackingLink number="1Z999AA10123456784" url="https://www.ups.com/track?tracknum=1Z999AA10123456784" />],
          ['unknown carrier', <TrackingLink number="CP-48211907" url={null} />],
        ]} />
      </Sample>
    </Stack>
  ),
}
