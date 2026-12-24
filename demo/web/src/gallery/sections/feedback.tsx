import { useQuery } from '@tanstack/react-query'
import {
  ActionButton, ActionErrors, ActionRefused, AutoGrid, Badge, Button, Mark, mark, Callout, Cluster, CopyChip, DetailList, DisabledReason,
  EmptyState, ErrorMessage, ErrorView, HelpProvider, HelpTip, Hint, NoticeScope, QueryState, SensitiveValue, Stack, StatCard,
  Text, Timeline, Tooltip, useNotices, type HelpEntry, type ListMeta, type RevealSource,
} from '@uniops/base-ui'
import { useState } from 'react'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

/** An error as the server answers a refused request (a business error: code + message). */
function serverError(code: string, message: string) {
  return Object.assign(new Error(message), { body: { error: { code, message, details: {} } } })
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

function BadgeDemo() {
  return (
    <Cluster>
      <Badge>neutral: Draft</Badge>
      <Badge variant="info">info: Confirmed</Badge>
      <Badge variant="success">success: Shipped</Badge>
      <Badge variant="warning">warning: On hold</Badge>
      <Badge variant="danger">danger: Cancelled</Badge>
      <Badge variant="dark">dark: Archived</Badge>
    </Cluster>
  )
}

function CalloutDemo() {
  return (
    <Stack gap={2}>
      <Callout tone="info" title="Automatic invoicing is on">Invoices are sent the morning after an order ships.</Callout>
      <Callout title="This customer is on hold">New orders for Contoso Ltd wait for a credit review before they are confirmed.</Callout>
      <Callout tone="danger" title="Login refused">The partner's SFTP server rejected the last two uploads.</Callout>
      <Callout tone="neutral" dismissible label="Import tip">Tip: a CSV with a header row is matched to the fields by name.</Callout>
    </Stack>
  )
}

function EmptyStateDemo() {
  return (
    <EmptyState title="No orders yet" description="Orders for Tailspin Toys appear here once one is placed or imported."
      action={<Button size="sm">New order</Button>} />
  )
}

function ErrorMessageDemo() {
  return (
    <Stack gap={2}>
      <ErrorMessage error={serverError('order.credit_limit', 'Credit limit exceeded for customer.')} />
      <ErrorMessage error={serverError('contact.email_taken', 'email is already used by another contact')}
        fieldLabels={{ email: 'Email address' }} />
      <ErrorMessage error={serverError('order.locked', 'order locked')}
        messages={{ 'order.locked': 'This order was invoiced and can no longer be changed.' }} />
    </Stack>
  )
}

function ErrorViewDemo() {
  const [tries, setTries] = useState(0)
  return (
    <Stack gap={1}>
      <ErrorView error={serverError('report.timeout', 'The sales report took too long to build.')} onRetry={() => setTries((n) => n + 1)} />
      <Hint>Try again pressed {tries} time{tries === 1 ? '' : 's'}</Hint>
    </Stack>
  )
}

type Mode = 'loaded' | 'loading' | 'failed'

interface OrderSummary { number: string; customer: string; total: string }

function QueryStateDemo() {
  const [mode, setMode] = useState<Mode>('loaded')
  const q = useQuery({
    queryKey: ['gallery', 'query-state', mode],
    retry: false,
    queryFn: async (): Promise<OrderSummary> => {
      if (mode === 'loading') return new Promise<OrderSummary>(() => {})  // never answers: the skeleton stays
      await wait(400)
      if (mode === 'failed') throw serverError('order.unavailable', 'The order could not be read.')
      return { number: 'SO-10482', customer: 'Northwind Traders', total: 'CAD 4,280.00' }
    },
  })
  return (
    <Stack gap={3}>
      <Cluster gap={2}>
        {(['loaded', 'loading', 'failed'] as const).map((m) => (
          <Button key={m} size="sm" variant={m === mode ? 'primary' : 'secondary'} onClick={() => setMode(m)}>{m}</Button>
        ))}
      </Cluster>
      <QueryState q={q} skeleton="h-16">
        {(o) => <DetailList items={[['Order', o.number], ['Customer', o.customer], ['Total', o.total]]} />}
      </QueryState>
    </Stack>
  )
}

function StatCardDemo() {
  const [opened, setOpened] = useState<string | null>(null)
  return (
    <Stack gap={3}>
      <AutoGrid min="10rem">
        <StatCard label="Open orders" count={42} onOpen={() => setOpened('Open orders')} />
        <StatCard label="Shipped today" count={17} tone="success" />
        <StatCard label="On hold" count={3} tone="warning" onOpen={() => setOpened('On hold')} />
        <StatCard label="Failed uploads" count={1} tone="danger" onOpen={() => setOpened('Failed uploads')} />
      </AutoGrid>
      <AutoGrid min="10rem">
        <StatCard compact label="Payment terms" count="Net 30" />
        <StatCard compact label="Credit limit" count="CAD 25,000" />
      </AutoGrid>
      <Hint>{opened ? `Would open the list behind "${opened}"` : 'A card with onOpen is a button: press one'}</Hint>
    </Stack>
  )
}

function TooltipDemo() {
  return (
    <Text size="sm">
      Ordered by <Tooltip tip="Partner code NWT-001">Northwind Traders</Tooltip> for delivery to <Tooltip tip="Warehouse WH-02, Mississauga">Mississauga</Tooltip>.
    </Text>
  )
}

const HELP: Record<string, HelpEntry>[] = [{
  'record.gallery.onHold': {
    title: 'On hold',
    body: 'The order is kept from shipping until someone releases it, usually after a credit review.',
    next: 'Open the order and press Release when the review is done.',
  },
  'record.gallery.po': { title: 'PO number', body: "The customer's own purchase order number. It is printed on the invoice." },
}]

function HelpTipDemo() {
  return (
    <HelpProvider layers={HELP}>
      <Stack gap={2}>
        <Cluster gap={1}><Text size="sm" weight="medium">PO number</Text><HelpTip id="record.gallery.po" /></Cluster>
        <Cluster gap={1}>
          <Text size="sm">Status:</Text>
          <HelpTip id="record.gallery.onHold"><Badge variant="warning">On hold</Badge></HelpTip>
          <Hint>(tap the badge)</Hint>
        </Cluster>
        <Cluster gap={1}>
          <Text size="sm">With an entry, no provider id:</Text>
          <HelpTip entry={{ title: 'Net 30', body: 'Payment is due 30 days after the invoice date.' }} />
        </Cluster>
      </Stack>
    </HelpProvider>
  )
}

function DisabledReasonDemo() {
  return (
    <Cluster gap={2}>
      <DisabledReason reason="An invoiced order can't be cancelled. Issue a credit note instead.">
        <Button variant="destructive" size="sm">Cancel order</Button>
      </DisabledReason>
      <DisabledReason reason={null}>
        <Button variant="secondary" size="sm">Duplicate order</Button>
      </DisabledReason>
    </Cluster>
  )
}

function CopyChipDemo() {
  return (
    <Cluster gap={2}>
      <Text size="sm">Tracking:</Text>
      <CopyChip text="1Z999AA10123456784" />
      <Text size="sm">Lot:</Text>
      <CopyChip text="LOT-2026-1142" />
    </Cluster>
  )
}

const CONTACT_META: ListMeta = {
  version: 1, fields: [], searchable: false, default_sort: [],
  sensitive: [{ path: 'email', kind: 'email', revealable: true }, { path: 'phone', kind: 'phone', revealable: false }],
}

/** A stand-in for a contacts resource: its meta says email may be revealed, phone not; reveal answers after a moment. */
const CONTACTS: RevealSource = {
  basePath: '/gallery/contacts',
  meta: async () => CONTACT_META,
  reveal: async (_id, field) => {
    await wait(500)
    return { field, value: field === 'email' ? 'hannah.okafor@northwind.example' : '+1 416 555 0142' }
  },
}

function SensitiveValueDemo() {
  return (
    <DetailList items={[
      ['Email', <SensitiveValue key="e" source={CONTACTS} id={7} path="email" label="email" value="h•••••@northwind.example" />],
      ['Phone', <SensitiveValue key="p" source={CONTACTS} id={7} path="phone" label="phone" value="+1 416 ••• ••42" />],
    ]} />
  )
}

function TimelineDemo() {
  return (
    <Timeline ariaLabel="Order SO-10482 activity" items={[
      { key: 5, when: '2026-12-12 14:05', who: 'System', title: 'Invoice INV-7731 sent', tone: 'success' },
      { key: 4, when: '2026-12-12 09:40', who: 'Marco Silva', title: 'Shipped', body: '2 pallets, tracking 1Z999AA10123456784', tone: 'info' },
      { key: 3, when: '2026-12-11 16:20', who: 'Priya Natarajan', title: 'Released from hold', body: 'Credit review passed' },
      { key: 2, when: '2026-12-11 10:02', who: 'System', title: 'Put on hold', body: 'Credit limit CAD 25,000 → exceeded by CAD 1,240', tone: 'warning' },
      { key: 1, when: '2026-12-10 08:15', who: 'Hannah Okafor', title: 'Order placed' },
    ]} />
  )
}

function ActionRefusedDemo() {
  const refused = new ActionRefused({ id: 10482, status: 'skipped', code: 'order.already_shipped', reason: 'The order has already shipped.' })
  return (
    <Stack gap={2}>
      <Hint>Not drawn by itself: the error runOne throws for a record action that was left out. It reads as any business error:</Hint>
      <ErrorMessage error={refused} />
      <ErrorMessage error={refused} messages={{ 'order.already_shipped': 'Shipped orders can only be returned, not cancelled.' }} />
    </Stack>
  )
}

function ActionErrorsDemo() {
  return (
    <div className="rounded border border-neutral-200 p-3">
      <ActionErrors>
        <Stack gap={2}>
          <Text size="sm">Send the order confirmation for SO-10482 to the customer.</Text>
          <Cluster gap={2}>
            <ActionButton size="sm" refreshes={false} onAction={async () => {
              await wait(400)
              throw serverError('mail.no_address', 'The customer has no email address on file.')
            }}>Send confirmation</ActionButton>
          </Cluster>
        </Stack>
      </ActionErrors>
    </div>
  )
}

function NoticeButtons() {
  const { notify } = useNotices()
  return (
    <Cluster gap={2}>
      <Button size="sm" variant="secondary" onClick={() => notify({ tone: 'success', text: '12 orders exported to orders.csv' })}>Success</Button>
      <Button size="sm" variant="secondary" onClick={() => notify({ tone: 'info', text: 'Prices update every night at 2:00' })}>Info</Button>
      <Button size="sm" variant="secondary" onClick={() => notify({ tone: 'warning', text: '3 of 15 orders were skipped: already shipped' })}>Warning</Button>
      <Button size="sm" variant="secondary" onClick={() => notify({
        tone: 'error', text: 'Refresh failed: the server could not be reached', key: 'refresh',
        action: { label: 'Retry', onClick: () => notify({ tone: 'success', text: 'Refreshed', key: 'refresh' }) },
      })}>Error</Button>
    </Cluster>
  )
}

function NoticeScopeDemo() {
  return (
    <NoticeScope>
      <Stack gap={2}>
        <Text size="sm" weight="medium">Today's shipments</Text>
        <Hint>Each button reports through useNotices; the status row below shows it, the bell keeps the history.</Hint>
        <NoticeButtons />
      </Stack>
    </NoticeScope>
  )
}

export const feedback: GallerySection = {
  id: 'feedback',
  title: 'Status and feedback',
  intro: "What a page says about a record's state, an empty or failed read, what an action did, and why something "
    + 'cannot be done now. Statuses, standing facts, errors and notices each have one form, the same on every page.',
  shows: ['Badge', 'Mark', 'Callout', 'EmptyState', 'ErrorMessage', 'ErrorView', 'QueryState', 'StatCard', 'Tooltip', 'HelpTip', 'DisabledReason',
    'CopyChip', 'SensitiveValue', 'Timeline', 'ActionErrors', 'NoticeScope'],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="Badge" use="A short status or tag beside a record: its state, its type, a flag">
        <BadgeDemo />
      </Sample>
      <Sample name="Mark" use="A label in a list's cell: one its search finds (coloured), or one shown only (grey, dashed: no search finds it)">
        <Cluster gap={2}>
          <Mark of="column" tone="success">Active</Mark>
          <Mark of={mark('Login refused', { field: 'auth_failed_at', op: 'not_null', value: null })} tone="danger">Login refused</Mark>
          <Mark of={null} title="Worked out when read">Overdue</Mark>
        </Cluster>
      </Sample>
      <Sample name="Callout" use="A standing fact about the page or the record (on hold, runs are off), not news; optionally dismissible">
        <CalloutDemo />
      </Sample>
      <Sample name="EmptyState" use="Where a list or a tab has nothing to show yet, with the action that fills it">
        <EmptyStateDemo />
      </Sample>
      <Sample name="ErrorMessage" use="One line under a form or an action saying why it was refused, in the module's words">
        <ErrorMessageDemo />
      </Sample>
      <Sample name="ErrorView" use="A failed read where its content would go, with Try again">
        <ErrorViewDemo />
      </Sample>
      <Sample name="QueryState" use="Every read's content area: a skeleton while loading, the error with Retry, then the data">
        <QueryStateDemo />
      </Sample>
      <Sample name="StatCard" use="A count with its label on a dashboard; pressing it opens the list behind the count">
        <StatCardDemo />
      </Sample>
      <Sample name="Tooltip" use="A short hint behind a name on hover or focus (a partner's code, a warehouse id)">
        <TooltipDemo />
      </Sample>
      <Sample name="HelpTip" use="A ? (or a tappable badge) beside what it explains, opening its help text from the HelpProvider">
        <HelpTipDemo />
      </Sample>
      <Sample name="DisabledReason" use="Wraps a control that can't be used now, so a tap, click or focus says why">
        <DisabledReasonDemo />
      </Sample>
      <Sample name="CopyChip" use="A value people paste elsewhere (a tracking number, a lot) that copies itself on click">
        <CopyChipDemo />
      </Sample>
      <Sample name="SensitiveValue" use="A masked personal value with an eye to reveal it, only for whom the list's meta allows">
        <SensitiveValueDemo />
      </Sample>
      <Sample name="Timeline" use="What happened to a record, newest first: when, who, what and its detail">
        <TimelineDemo />
      </Sample>
      <Sample name="ActionRefused" use="The error a one-record action throws when it was skipped or failed; shown with ErrorMessage">
        <ActionRefusedDemo />
      </Sample>
      <Sample name="ActionErrors" use="A dialog's or panel's slot that shows the last refused action inside it, beside where it was asked">
        <ActionErrorsDemo />
      </Sample>
      <Sample name="NoticeScope" use="A status row for a dashboard section that is neither a list nor a sheet; reported to with useNotices">
        <NoticeScopeDemo />
      </Sample>
    </Stack>
  ),
}
