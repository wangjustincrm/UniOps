import { useState } from 'react'
import { Building2, MapPin, Store } from 'lucide-react'
import {
  Badge, Button, DiffTable, EntityChangeDiff, LocalTable, Stack, Text, TreePage, TreePicker, TreeTable, TreeView,
  columnsOf, formatMoney, type ColumnDef, type EntityChangeShape, type FoundNode, type TreeColumn, type TreeKind, type TreeTableNode,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { groupsTree } from '../memoryClient'

// ── LocalTable: an order's lines, already in memory ─────────────────────────

interface Line { id: number; item: string; description: string; qty: number; uom: string; price: string; amount: string }
const LINES: Line[] = [
  { id: 1, item: 'CF0093', description: 'Whole milk 2 L', qty: 120, uom: 'EA', price: '3.45', amount: '414.00' },
  { id: 2, item: 'CF0107', description: 'Skim milk 1 L', qty: 80, uom: 'EA', price: '1.95', amount: '156.00' },
  { id: 3, item: 'BT0012', description: 'Salted butter 454 g', qty: 48, uom: 'EA', price: '5.10', amount: '244.80' },
  { id: 4, item: 'YG0450', description: 'Greek yogurt 750 g', qty: 36, uom: 'EA', price: '4.25', amount: '153.00' },
]
const col = columnsOf<Line>()
const LINE_COLUMNS: ColumnDef<Line, unknown>[] = [
  col.text('item', 'Item'),
  col.text('description', 'Description'),
  col.number('qty', 'Qty', { unit: 'EA' }),
  col.money('price', 'Price'),
  col.money('amount', 'Amount'),
]
const total = LINES.reduce((n, l) => n + Number(l.amount), 0)

function OrderLines() {
  return (
    <LocalTable<Line> ariaLabel="Order lines" columns={LINE_COLUMNS} rows={LINES} rowKey={(r) => r.id}
      sortable={['item', 'qty', 'amount']} initialSort={{ id: 'item', desc: false }}
      footer={['Total', '', '', '', formatMoney(total, 'CAD')]} />
  )
}

// ── DiffTable: a received file against the one that would be built ─────────

const SEGMENTS = [
  { left: 'ISA*00*          *00*', right: 'ISA*00*          *00*', same: true },
  { left: 'W05*N*1019062*PO-4471', right: 'W05*N*1019062*PO-4471', same: true },
  { left: 'N1*ST*Loblaws DC Ajax', right: 'N1*ST*Loblaws DC Ajax', same: true },
  { left: 'W01*120*EA**VN*CF0093', right: 'W01*96*EA**VN*CF0093', same: false },
  { left: null, right: 'W01*48*EA**VN*BT0012', same: false },
  { left: 'SE*7*0001', right: 'SE*8*0001', same: false },
]

// ── EntityChangeDiff: one record's change in an audit log ───────────────────

const CHANGE: EntityChangeShape = {
  id: 1, at: '2026-12-01T14:32:05Z', user_name: 'Dana Clarke', action: 'update', entity: 'Company', entity_id: '3',
  before: { credit_limit: '10000.00', status: 'On hold', terms: 'Net 30', city: 'Toronto' },
  after: { credit_limit: '15000.00', status: 'Active', terms: 'Net 45', city: 'Toronto' },
  reason: 'Annual credit review',
}

// ── the tree samples: customer groups in memory ─────────────────────────────

const KINDS: Record<string, TreeKind> = {
  channel: { icon: <Store aria-hidden className="h-4 w-4" />, label: 'Channel' },
  account: { icon: <Building2 aria-hidden className="h-4 w-4" />, label: 'Account' },
  region: { icon: <MapPin aria-hidden className="h-4 w-4" />, label: 'Region' },
}

function Groups() {
  const [chosen, setChosen] = useState<string | null>(null)
  return (
    <Stack gap={2}>
      <div className="max-w-sm rounded-md border border-neutral-200 p-2">
        <TreeView aria-label="Customer groups" load={groupsTree.children} kinds={KINDS} onSelect={(n) => setChosen(n.name ?? null)}
          badge={(n) => (n.auto_created ? <Badge variant="warning">to review</Badge> : null)} />
      </div>
      <Text size="sm" tone="muted">{chosen ? `Chosen: ${chosen}` : 'Arrow keys move, → opens, Enter chooses.'}</Text>
    </Stack>
  )
}

function PickGroup() {
  const [picked, setPicked] = useState<FoundNode | null>(null)
  return (
    <Stack gap={2}>
      <TreePicker client={groupsTree} label="Choose an account" kinds={KINDS} allowKinds={['account']} onPick={setPicked}
        trigger={<Button type="button" variant="secondary">{picked ? picked.path.map((p) => p.name).join(' › ') : 'Choose an account…'}</Button>} />
      <Text size="sm" tone="muted">Type part of a name, or browse; only accounts can be chosen.</Text>
    </Stack>
  )
}

// TreeTable: a roll-up report, each group's figures beside it, opened level by level.
type SalesNode = TreeTableNode & { orders: number; revenue: number }
const s = (id: number, name: string, kind: string, child_count: number, orders: number, revenue: number): SalesNode =>
  ({ id, name, kind, child_count, orders, revenue })
const ROOTS: SalesNode[] = [s(1, 'Retail', 'channel', 2, 412, 186_400), s(2, 'Food service', 'channel', 1, 96, 54_250), s(3, 'Online', 'channel', 0, 233, 21_870)]
const UNDER: Record<number, SalesNode[]> = {
  1: [s(10, 'Loblaws', 'account', 2, 260, 121_300), s(11, 'Sobeys', 'account', 0, 152, 65_100)],
  2: [s(20, 'Sysco', 'account', 0, 96, 54_250)],
  10: [s(100, 'Ontario', 'region', 0, 190, 88_900), s(101, 'Quebec', 'region', 0, 70, 32_400)],
}
const SALES_COLUMNS: TreeColumn<SalesNode>[] = [
  { id: 'orders', header: 'Orders', cell: (l) => l.node.orders.toLocaleString('en-CA'), text: (l) => String(l.node.orders) },
  { id: 'revenue', header: 'Revenue', help: 'Invoiced, before tax', cell: (l) => formatMoney(l.node.revenue, 'CAD'), text: (l) => String(l.node.revenue) },
]
const loadUnder = async (n: SalesNode) => { await new Promise((r) => setTimeout(r, 150)); return UNDER[n.id] ?? [] }

export const tables: GallerySection = {
  id: 'tables',
  title: 'Tables and trees',
  intro: 'Rows already in memory (LocalTable and the two diffs built on it), and trees: browsed, chosen from, '
    + 'rolled up with figures, or managed as a page. Every tree here is in memory, with the same client a real tree API gives.',
  shows: ['LocalTable', 'DiffTable', 'EntityChangeDiff', 'TreeView', 'TreeTable', 'TreePicker', 'TreePage'],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="LocalTable" use="A detail panel's rows already loaded (order lines, shipments): sorted in the browser, a totals footer">
        <OrderLines />
      </Sample>
      <Sample name="DiffTable" use="Two versions side by side, one line per row: a file received against the one that would be built">
        <DiffTable ariaLabel="Shipment file segments" leftLabel="Received" rightLabel="Would build" rows={SEGMENTS} />
      </Sample>
      <Sample name="EntityChangeDiff" use="One record's change in an audit log: each changed property, before and after">
        <EntityChangeDiff change={CHANGE} />
      </Sample>
      <Sample name="TreeView" use="Browse a tree level by level with the keyboard (a tree page's left side, a picker's browse)">
        <Groups />
      </Sample>
      <Sample name="TreeTable" use="A roll-up report: each group with its figures, opened level by level">
        <TreeTable<SalesNode> ariaLabel="Sales by customer group" nameHeader="Customer group" roots={ROOTS} load={loadUnder}
          columns={SALES_COLUMNS} kinds={KINDS}
          footer={['Total', ROOTS.reduce((n, r) => n + r.orders, 0).toLocaleString('en-CA'), formatMoney(ROOTS.reduce((n, r) => n + r.revenue, 0), 'CAD')]} />
      </Sample>
      <Sample name="TreePicker" use="A form field that takes a node of a tree: search by name with each hit's path, or browse">
        <PickGroup />
      </Sample>
      <Sample name="TreePage" use="A tree as a page: browse, then rename, add under, move, archive the chosen node; review the ones made automatically">
        <TreePage title="Customer groups" client={groupsTree} kinds={KINDS} canWrite
          hint="Orders and reports roll up along this tree." autoCreatedNote="Made from an order — to review" />
      </Sample>
    </Stack>
  ),
}
