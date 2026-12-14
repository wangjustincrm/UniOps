import {
  AutoGrid, Badge, Button, Cluster, Columns, DetailList, HelpProvider, Hint, Icon, Kbd, Muted, PageHeader, Responsive, Section,
  Skeleton, Stack, Text, type HelpEntry,
} from '@uniops/base-ui'
import { Building2, Mail, Phone, Plus, User } from 'lucide-react'
import type { ReactNode } from 'react'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

/** A small labelled box, to make a layout's cells visible. */
function Cell({ children }: { children: ReactNode }) {
  return <div className="rounded border border-neutral-200 bg-neutral-50 px-3 py-2 text-sm">{children}</div>
}

const COMPANIES = ['Northwind Traders', 'Contoso Ltd', 'Fabrikam Inc', 'Adventure Works', 'Tailspin Toys', 'Litware Inc']

function StackDemo() {
  return (
    <Columns cols={1} md={2} gap={4}>
      <Stack gap={1}>
        <Hint>gap=1: a label over its value</Hint>
        <Stack gap={1}>
          <Text tone="muted" size="sm">Account manager</Text>
          <Text>Priya Natarajan</Text>
        </Stack>
      </Stack>
      <Stack gap={3}>
        <Hint>gap=3: a panel's parts</Hint>
        <Stack gap={3}>
          <Cell>Order SO-10482 · Northwind Traders</Cell>
          <Cell>3 lines · CAD 4,280.00</Cell>
          <Cell>Ship by 2026-12-18</Cell>
        </Stack>
      </Stack>
    </Columns>
  )
}

function ClusterDemo() {
  return (
    <Stack gap={3}>
      <Cluster>
        <Badge variant="info">Wholesale</Badge>
        <Badge variant="success">Active</Badge>
        <Badge>Ontario</Badge>
        <Badge>Net 30</Badge>
        <Badge variant="warning">Credit review</Badge>
      </Cluster>
      <Cluster justify="between">
        <Text weight="medium">Contoso Ltd</Text>
        <Cluster gap={2}>
          <Button variant="secondary" size="sm">Edit</Button>
          <Button size="sm">New order</Button>
        </Cluster>
      </Cluster>
      <Text>
        Placed by <Cluster inline gap={1}><Icon icon={User} size={3.5} tone="faint" /><Text weight="medium">Marco Silva</Text></Cluster> on 2026-12-11.
      </Text>
    </Stack>
  )
}

function ColumnsDemo() {
  return (
    <Stack gap={3}>
      <Hint>cols=1 sm=2 lg=4: one on a phone, two on a tablet, four on a desktop</Hint>
      <Columns cols={1} sm={2} lg={4}>
        {['Open orders 42', 'Shipped today 17', 'On hold 3', 'Invoiced CAD 81,240'].map((t) => <Cell key={t}>{t}</Cell>)}
      </Columns>
      <Hint>scrollOnPhone sm=3: one row that scrolls sideways on a phone</Hint>
      <Columns scrollOnPhone sm={3}>
        {['Draft 5', 'Confirmed 28', 'Delivered 112'].map((t) => <Cell key={t}><span className="whitespace-nowrap">{t}</span></Cell>)}
      </Columns>
    </Stack>
  )
}

function AutoGridDemo() {
  return (
    <Stack gap={3}>
      <Hint>min="10rem": as many columns as fit; narrow the window to see them wrap</Hint>
      <AutoGrid min="10rem">
        {COMPANIES.map((c) => <Cell key={c}>{c}</Cell>)}
      </AutoGrid>
      <Hint>fill: two items keep their width instead of stretching across the row</Hint>
      <AutoGrid min="10rem" fill>
        {COMPANIES.slice(0, 2).map((c) => <Cell key={c}>{c}</Cell>)}
      </AutoGrid>
    </Stack>
  )
}

function ResponsiveDemo() {
  const card = (
    <Responsive className="rounded border border-neutral-200 p-3">
      <div className="flex flex-col gap-2 @sm:flex-row @sm:items-center @sm:justify-between">
        <Stack gap={0.5}>
          <Text weight="medium">Fabrikam Inc</Text>
          <Muted>orders@fabrikam.example</Muted>
        </Stack>
        <Badge variant="success">Active</Badge>
      </div>
    </Responsive>
  )
  return (
    <Stack gap={3}>
      <Hint>The same card in a wide box and in a narrow one: it follows its own box (@sm:…), not the window</Hint>
      <Columns cols={1} md={2}>
        <div>{card}</div>
        <div className="max-w-[14rem]">{card}</div>
      </Columns>
    </Stack>
  )
}

function SectionDemo() {
  return (
    <Columns cols={1} md={2} gap={4}>
      <Section title="Billing address" actions={<Button variant="secondary" size="sm">Edit</Button>}>
        <Text size="sm">200 King St W, Suite 1200<br />Toronto, ON M5H 3T4<br />Canada</Text>
      </Section>
      <Section title="Notes" plain>
        <Muted>plain: no card, for a part of a sheet that already has its frame.</Muted>
      </Section>
    </Columns>
  )
}

const PAGE_HELP: Record<string, HelpEntry>[] = [{
  'record.gallery.orders': {
    title: 'Orders',
    body: 'Every sales order, newest first. Open one to see its lines, shipments and invoices.',
    tasks: ['Find an order by its number or customer', 'Put an order on hold'],
  },
}]

function PageHeaderDemo() {
  return (
    <HelpProvider layers={PAGE_HELP}>
      <Stack gap={4}>
        <PageHeader title="Orders" help="record.gallery.orders"
          actions={<><Button variant="secondary" size="sm">Export</Button><Button size="sm"><Plus className="h-4 w-4" />New order</Button></>} />
        <PageHeader title="Contacts" />
      </Stack>
    </HelpProvider>
  )
}

function DetailListDemo() {
  return (
    <DetailList items={[
      ['Name', 'Hannah Okafor'],
      ['Company', 'Northwind Traders'],
      ['Email', 'hannah.okafor@northwind.example'],
      ['Phone', '+1 416 555 0142'],
      ['Customer since', '2021-03-15'],
      ['Fax', ''],
    ]} />
  )
}

function TextDemo() {
  return (
    <Stack gap={2}>
      <Text size="base" weight="semibold">size base, semibold: Northwind Traders</Text>
      <Text weight="medium">weight medium: Order SO-10482</Text>
      <Text size="sm">size sm: Shipped from the Mississauga warehouse.</Text>
      <Text size="xs" tone="faint">size xs, faint: updated 3 minutes ago</Text>
      <Cluster gap={3}>
        <Text tone="success">success: Paid</Text>
        <Text tone="warning">warning: Due in 2 days</Text>
        <Text tone="danger">danger: Overdue</Text>
        <Text tone="primary">primary: 12 selected</Text>
      </Cluster>
      <Text nums>nums: CAD 1,204.50 · CAD 98.00 · CAD 11,830.25</Text>
      <div className="max-w-[16rem]"><Text wrap="truncate" as="p">wrap truncate: Adventure Works Cycles, Eastern Canada distribution</Text></div>
    </Stack>
  )
}

function MutedDemo() {
  return (
    <Stack gap={1}>
      <Text>Contoso Ltd <Muted>(no orders yet)</Muted></Text>
      <Text>Delivery window: <Muted>not set</Muted></Text>
    </Stack>
  )
}

function HintDemo() {
  return (
    <Stack gap={1}>
      <Text weight="medium" size="sm">Purchase order number</Text>
      <div className="h-9 w-64 rounded border border-neutral-300 bg-white" />
      <Hint>The customer's own number; it is printed on the invoice.</Hint>
    </Stack>
  )
}

function KbdDemo() {
  return (
    <Stack gap={1}>
      <Text size="sm">Press <Kbd>J</Kbd> / <Kbd>K</Kbd> to move to the next or previous order.</Text>
      <Text size="sm"><Kbd>Esc</Kbd> closes the sheet; <Kbd>Ctrl</Kbd> + <Kbd>Enter</Kbd> saves.</Text>
    </Stack>
  )
}

function IconDemo() {
  return (
    <Stack gap={3}>
      <Cluster gap={4}>
        {([3, 3.5, 4, 5] as const).map((s) => (
          <Cluster key={s} gap={1}><Icon icon={Building2} size={s} /><Hint>size {s}</Hint></Cluster>
        ))}
      </Cluster>
      <Cluster gap={4}>
        <Cluster gap={1}><Icon icon={Mail} tone="primary" label="Email" /><Text size="sm">tone primary, with label</Text></Cluster>
        <Cluster gap={1}><Icon icon={Phone} tone="faint" /><Text size="sm">tone faint, decoration</Text></Cluster>
        <Cluster gap={1}><Icon icon={User} tone="danger" /><Text size="sm">tone danger</Text></Cluster>
      </Cluster>
    </Stack>
  )
}

function SkeletonDemo() {
  return (
    <Stack gap={2}>
      <Skeleton className="w-48" />
      <Skeleton className="w-72" />
      <Skeleton className="h-20 w-full" />
    </Stack>
  )
}

export const layout: GallerySection = {
  id: 'layout',
  title: 'Layout and text',
  intro: 'The boxes a page is laid out with and the runs of text inside them. They react to their own width, so the same '
    + 'page fits a desktop, a narrow sheet and a phone; a page never writes its own flex, grid or text classes.',
  shows: ['Stack', 'Cluster', 'Columns', 'AutoGrid', 'Responsive', 'Section', 'PageHeader', 'DetailList', 'Text', 'Muted', 'Hint', 'Kbd', 'Icon', 'Skeleton'],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="Stack" use="Things one under the other with a set gap: a panel's parts, a label over its value">
        <StackDemo />
      </Sample>
      <Sample name="Cluster" use="A row that wraps: badges, a group of buttons, a label and its value; inline inside text">
        <ClusterDemo />
      </Sample>
      <Sample name="Columns" use="A fixed number of columns per breakpoint, when the count is the design (stat tiles, a details grid)">
        <ColumnsDemo />
      </Sample>
      <Sample name="AutoGrid" use="As many columns as fit, each at least min wide: cards, tiles, form fields">
        <AutoGridDemo />
      </Sample>
      <Sample name="Responsive" use="A box whose contents follow its width (@sm:…), for a card that sits in a sheet or a page">
        <ResponsiveDemo />
      </Sample>
      <Sample name="Section" use="A titled block in a tab or a sheet (a card), or plain inside a frame that is already there">
        <SectionDemo />
      </Sample>
      <Sample name="PageHeader" use="The title of every page, its main actions on the right and an optional ? to the page's help">
        <PageHeaderDemo />
      </Sample>
      <Sample name="DetailList" use="Label / value pairs of one record in a detail sheet; an empty value shows a dash">
        <DetailListDemo />
      </Sample>
      <Sample name="Text" use="Any run of text with a set tone, size, weight, tabular figures or wrapping">
        <TextDemo />
      </Sample>
      <Sample name="Muted" use="A secondary note at the size around it: an empty value, a remark in a cell">
        <MutedDemo />
      </Sample>
      <Sample name="Hint" use="A small line of explanation under or beside a field or a control">
        <HintDemo />
      </Sample>
      <Sample name="Kbd" use="A key or a shortcut named in help text">
        <KbdDemo />
      </Sample>
      <Sample name="Icon" use="A lucide icon at one of the set sizes and tones; with a label it is read aloud">
        <IconDemo />
      </Sample>
      <Sample name="Skeleton" use="A grey placeholder where content goes while it loads">
        <SkeletonDemo />
      </Sample>
    </Stack>
  ),
}
