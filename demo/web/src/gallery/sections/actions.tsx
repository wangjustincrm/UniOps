import { useState } from 'react'
import { z } from 'zod'
import { Archive, Copy, Mail, Pencil, Plus, Printer, RefreshCw, Trash2, Upload } from 'lucide-react'
import {
  ActionBar, ActionButton, AlertDialog, AlertDialogAction, AlertDialogCancel, AskHost, Button, Cluster, Collapsible,
  ConfirmAction, ContextMenuAt, Dialog, DownloadButton, FileViewer, FormDialog, IconButton, NoticeScope, Popover,
  RowActions, SchemaForm, Stack, Tabs, Text, Toolbar, ViewFileButton, ask, saveFile,
  type FieldSpec, type FileData, type FileSource,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'
import { api } from '../../api'

// Synthetic data only: nothing here calls a server. An "action" is a promise that settles after a short delay.
const wait = (ms = 900) => new Promise<void>((resolve) => setTimeout(resolve, ms))
const works = async () => { await wait() }
const fails = async () => { await wait(); throw new Error('Order SO-10482 is already invoiced and cannot be changed.') }

const CONTACTS = [
  { id: 1, name: 'Maria Chen', company: 'Northwind Foods', email: 'maria.chen@northwind.example' },
  { id: 2, name: 'Daniel Okafor', company: 'Lakeside Dairy Co.', email: 'd.okafor@lakeside.example' },
  { id: 3, name: 'Sofia Rossi', company: 'Blue Harbor Market', email: 'sofia@blueharbor.example' },
]

const ORDERS_CSV = [
  'order,customer,date,total',
  'SO-10480,Northwind Foods,2026-12-01,1240.00',
  'SO-10481,Lakeside Dairy Co.,2026-12-03,860.50',
  'SO-10482,Blue Harbor Market,2026-12-08,2315.75',
].join('\n')

const ordersFile = (): FileData => ({ blob: new Blob([ORDERS_CSV], { type: 'text/csv' }), name: 'orders-december.csv', type: 'text/csv' })

const ORDERS_SOURCE: FileSource = {
  key: 'orders-december', title: 'December orders',
  load: async () => { await wait(400); return ordersFile() },
}
const NOTE_SOURCE: FileSource = {
  key: 'packing-note', title: 'Packing note SO-10481',
  load: async () => {
    await wait(400)
    const text = 'Packing note\nOrder: SO-10481\nCustomer: Lakeside Dairy Co.\nCartons: 12\nPallet: 1 (shrink-wrapped)\n'
    return { blob: new Blob([text], { type: 'text/plain' }), name: 'packing-note-SO-10481.txt', type: 'text/plain' }
  },
}
// A real PDF from the server: the base's document layout (uniops_base/pdf.py) on made-up data (demo_app/samples.py).
const DOCUMENT_SOURCE: FileSource = {
  key: 'sample-document', title: 'Sample purchase order (PDF)',
  load: () => api.file('/samples/document.pdf', 'sample-document.pdf'),
}
const MISSING_SOURCE: FileSource = {
  key: 'missing', title: 'Invoice INV-2207',
  load: async () => { await wait(400); throw new Error('the file was removed from the archive') },
}

function Buttons() {
  return (
    <Stack gap={3}>
      <Cluster>
        <Button>Save contact</Button>
        <Button variant="secondary">Cancel</Button>
        <Button variant="destructive">Delete order</Button>
        <Button variant="ghost">Show details</Button>
        <Button variant="success-outline">Mark delivered</Button>
      </Cluster>
      <Cluster>
        <Button size="sm">Small</Button>
        <Button size="md">Medium</Button>
        <Button size="lg">Large</Button>
        <Button size="icon" variant="secondary" aria-label="Add contact"><Plus className="h-4 w-4" aria-hidden /></Button>
        <Button size="icon-sm" variant="secondary" aria-label="Print order"><Printer className="h-4 w-4" aria-hidden /></Button>
        <Button disabled>Disabled</Button>
      </Cluster>
    </Stack>
  )
}

function IconButtons() {
  const [pending, setPending] = useState(false)
  const refresh = () => { setPending(true); void wait(1200).then(() => setPending(false)) }
  return (
    <Cluster>
      <IconButton label="Edit contact" icon={<Pencil className="h-4 w-4" />} onClick={() => undefined} />
      <IconButton label="Email Maria Chen" icon={<Mail className="h-4 w-4" />} onClick={() => undefined} />
      <IconButton label="Refresh balance" icon={<RefreshCw className="h-4 w-4" />} onClick={refresh} pending={pending} />
      <IconButton label="Archive company" icon={<Archive className="h-4 w-4" />} onClick={() => undefined} disabled
        disabledReason="It still has 3 open orders." />
    </Cluster>
  )
}

function ActionButtons() {
  return (
    <NoticeScope>
      <Cluster>
        <ActionButton onAction={works} pendingLabel="Sending…" done="Order confirmation sent to Maria Chen" refreshes={false}>
          Send confirmation
        </ActionButton>
        <ActionButton variant="secondary" onAction={fails} pendingLabel="Saving…" failPrefix="Could not change the order" refreshes={false}>
          Change quantity (fails)
        </ActionButton>
        <ActionButton variant="secondary" onAction={works} disabled disabledReason="Pick a ship date first." refreshes={false}>
          Release to warehouse
        </ActionButton>
        <ActionButton variant="destructive" permission="orders.cancel" whenDenied="disable" onAction={works} refreshes={false}>
          Cancel order (no permission)
        </ActionButton>
      </Cluster>
    </NoticeScope>
  )
}

function ActionBars() {
  return (
    <div className="rounded-md border border-dashed border-neutral-300 p-3">
      <Stack gap={3}>
        <Text tone="muted" size="sm">Contact: Daniel Okafor, Lakeside Dairy Co.</Text>
        <ActionBar>
          <Button variant="secondary">Cancel</Button>
          <Button>Save contact</Button>
        </ActionBar>
      </Stack>
    </div>
  )
}

function ConfirmActions() {
  const [which, setWhich] = useState<'resend' | 'cancel' | 'hold' | null>(null)
  const close = (o: boolean) => { if (!o) setWhich(null) }
  return (
    <NoticeScope>
      <Cluster>
        <Button variant="secondary" onClick={() => setWhich('resend')}>Resend invoice</Button>
        <Button variant="destructive" onClick={() => setWhich('cancel')}>Cancel order</Button>
        <Button variant="secondary" onClick={() => setWhich('hold')}>Release hold (fails)</Button>
      </Cluster>
      <ConfirmAction open={which === 'resend'} onOpenChange={close} title="Resend invoice INV-2207?"
        description="Northwind Foods gets the invoice again by email." confirmLabel="Resend" sends="an email to the customer"
        onConfirm={works} done="Invoice INV-2207 sent again" refreshes={false} />
      <ConfirmAction open={which === 'cancel'} onOpenChange={close} title="Cancel order SO-10481?" destructive
        description="The order is cancelled and its stock reservation released." confirmLabel="Cancel order"
        reason={{ label: 'Why is it cancelled?' }} onConfirm={works} done="Order SO-10481 cancelled" refreshes={false} />
      <ConfirmAction open={which === 'hold'} onOpenChange={close} title="Release the hold on SO-10482?"
        confirmLabel="Release" onConfirm={fails} refreshes={false} />
    </NoticeScope>
  )
}

function AskHostDemo() {
  const [answer, setAnswer] = useState<string>('Not asked yet.')
  const discard = async () => {
    const yes = await ask({ title: 'Discard your changes?', description: 'The new phone number for Sofia Rossi is not saved.',
      confirmLabel: 'Discard', cancelLabel: 'Keep editing', destructive: true })
    setAnswer(yes ? 'Discarded.' : 'Kept editing.')
  }
  const merge = async () => {
    const yes = await ask({ title: 'Merge the two Northwind Foods companies?', confirmLabel: 'Merge' })
    setAnswer(yes ? 'Merged.' : 'Not merged.')
  }
  return (
    <Stack gap={2}>
      {/* The app mounts one AskHost at its root; this one makes the sample work on its own. */}
      <AskHost />
      <Cluster>
        <Button variant="secondary" onClick={() => { void discard() }}>Close the contact form</Button>
        <Button variant="secondary" onClick={() => { void merge() }}>Merge companies</Button>
      </Cluster>
      <Text size="sm" tone="muted" aria-live="polite">Answer: {answer}</Text>
    </Stack>
  )
}

function AlertDialogs() {
  const [open, setOpen] = useState(false)
  const [deleted, setDeleted] = useState(false)
  return (
    <Stack gap={2}>
      <Cluster>
        <Button variant="destructive" onClick={() => setOpen(true)} disabled={deleted}>Delete contact</Button>
        {deleted && <Button variant="ghost" onClick={() => setDeleted(false)}>Undo</Button>}
      </Cluster>
      <Text size="sm" tone="muted">{deleted ? 'Maria Chen was deleted.' : 'Maria Chen, Northwind Foods'}</Text>
      <AlertDialog open={open} onOpenChange={setOpen} title="Delete Maria Chen?"
        description="Her contact details are removed from Northwind Foods. Past orders keep her name.">
        <div className="mt-2 flex justify-end gap-2">
          <AlertDialogCancel asChild><Button variant="secondary">Cancel</Button></AlertDialogCancel>
          <AlertDialogAction asChild><Button variant="destructive" onClick={() => setDeleted(true)}>Delete</Button></AlertDialogAction>
        </div>
      </AlertDialog>
    </Stack>
  )
}

function Dialogs() {
  const [open, setOpen] = useState(false)
  const c = CONTACTS[1]
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>Show contact card</Button>
      <Dialog open={open} onOpenChange={setOpen} title={c.name} description={c.company}
        footer={<Button onClick={() => setOpen(false)}>Close</Button>}>
        <Stack gap={1}>
          <Text>{c.email}</Text>
          <Text tone="muted" size="sm">Buyer since 2021 · 46 orders · last order SO-10481</Text>
        </Stack>
      </Dialog>
    </>
  )
}

const contactSchema = z.object({
  name: z.string().trim().min(2, 'At least 2 characters'),
  company: z.string().trim().min(1, 'Required'),
  email: z.string().trim().email('Not an email address'),
  role: z.string(),
})
const CONTACT_FIELDS: FieldSpec[] = [
  { name: 'name', label: 'Name', required: true },
  { name: 'company', label: 'Company', required: true },
  { name: 'email', label: 'Email', type: 'email', required: true },
  { name: 'role', label: 'Role', type: 'select', options: [
    { value: 'buyer', label: 'Buyer' }, { value: 'accounts', label: 'Accounts payable' }, { value: 'owner', label: 'Owner' },
  ] },
]

function FormDialogs() {
  const [open, setOpen] = useState<'new' | 'fail' | null>(null)
  const close = (o: boolean) => { if (!o) setOpen(null) }
  return (
    <NoticeScope>
      <Cluster>
        <Button onClick={() => setOpen('new')}><Plus className="h-4 w-4" aria-hidden />New contact</Button>
        <Button variant="secondary" onClick={() => setOpen('fail')}>Edit contact (save fails)</Button>
      </Cluster>
      <FormDialog open={open === 'new'} onOpenChange={close} title="New contact" description="A person at a customer or supplier.">
        <SchemaForm schema={contactSchema} fields={CONTACT_FIELDS} defaultValues={{ name: '', company: '', email: '', role: 'buyer' }}
          submitLabel="Create contact" onCancel={() => setOpen(null)} onSubmit={works}
          done="Contact created" after={() => setOpen(null)} />
      </FormDialog>
      <FormDialog open={open === 'fail'} onOpenChange={close} title="Edit Sofia Rossi">
        <SchemaForm schema={contactSchema} fields={CONTACT_FIELDS}
          defaultValues={{ name: 'Sofia Rossi', company: 'Blue Harbor Market', email: 'sofia@blueharbor.example', role: 'owner' }}
          onCancel={() => setOpen(null)}
          onSubmit={async () => { await wait(); throw new Error('Another contact already uses this email address.') }} />
      </FormDialog>
    </NoticeScope>
  )
}

function Popovers() {
  return (
    <Popover trigger={<Button variant="secondary">Credit status</Button>} className="w-64">
      <Stack gap={1} className="p-1">
        <Text weight="medium">Northwind Foods</Text>
        <Text size="sm" nums>Credit limit 25,000.00</Text>
        <Text size="sm" nums>Open balance 18,420.50</Text>
        <Text size="sm" tone="warning">74% used: new orders over 6,500 need approval.</Text>
      </Stack>
    </Popover>
  )
}

function Collapsibles() {
  return (
    <Stack gap={2}>
      <Collapsible title="Delivery instructions">
        <Text size="sm">Dock 3, between 07:00 and 11:00. Call the receiver 30 minutes before arrival.</Text>
      </Collapsible>
      <Collapsible title="Raw order message (EDI 850)" defaultOpen>
        <pre className="overflow-x-auto font-mono text-xs">{'BEG*00*SA*SO-10482**20261208~\nPO1*1*24*CA*41.50**VN*CRM-1L~'}</pre>
      </Collapsible>
    </Stack>
  )
}

function TabsDemo() {
  return (
    <Tabs ariaLabel="Company sections" items={[
      { value: 'contacts', label: 'Contacts', count: CONTACTS.length, content: (
        <Stack gap={1}>{CONTACTS.map((c) => <Text key={c.id} size="sm">{c.name} · {c.company}</Text>)}</Stack>
      ) },
      { value: 'orders', label: 'Orders', count: 46, attention: 'warning', content: <Text size="sm">2 orders wait for a ship date.</Text> },
      { value: 'invoices', label: 'Invoices', attention: 'danger', content: <Text size="sm">INV-2207 is 14 days overdue.</Text> },
      { value: 'audit', label: 'History', disabled: true, content: null },
    ]} />
  )
}

function Toolbars() {
  const [last, setLast] = useState('Nothing yet.')
  return (
    <Stack gap={2}>
      <Toolbar label="Orders" collapseBelow={640}
        items={[
          { label: 'Import', icon: <Upload className="h-4 w-4" aria-hidden />, onSelect: () => setLast('Import'), collapse: true },
          { label: 'Print picking list', icon: <Printer className="h-4 w-4" aria-hidden />, onSelect: () => setLast('Print picking list'), collapse: true },
          { label: 'Duplicate', icon: <Copy className="h-4 w-4" aria-hidden />, onSelect: () => setLast('Duplicate'), collapse: true },
        ]}
        more={[{ label: 'Archive delivered orders', onSelect: () => setLast('Archive delivered orders') }]}
        end={<Button size="sm" onClick={() => setLast('New order')}><Plus className="h-4 w-4" aria-hidden />New order</Button>} />
      <Text size="sm" tone="muted">Last chosen: {last} (make the window narrow: the marked items move into More)</Text>
    </Stack>
  )
}

function RowActionsDemo() {
  return (
    <NoticeScope>
      <table className="w-full text-sm">
        <tbody>
          {CONTACTS.map((c, i) => (
            <tr key={c.id} className="border-b border-neutral-100">
              <td className="py-1.5">{c.name}</td>
              <td className="py-1.5 text-neutral-600">{c.company}</td>
              <td className="py-1.5">
                <RowActions actions={[
                  { key: 'email', label: `Email ${c.name}`, icon: <Mail className="h-4 w-4" />, onAction: works, done: `Email sent to ${c.name}` },
                  { key: 'sync', label: 'Sync to accounting', icon: <RefreshCw className="h-4 w-4" />, onAction: i === 2 ? fails : works,
                    done: `${c.company} synced` },
                  { key: 'delete', label: 'Delete contact', icon: <Trash2 className="h-4 w-4" />, onAction: works, done: `${c.name} deleted`,
                    disabled: i === 0, disabledReason: i === 0 ? 'The main contact of a company cannot be deleted.' : undefined,
                    confirm: { title: `Delete ${c.name}?`, description: 'Past orders keep the name.', confirmLabel: 'Delete' } },
                ]} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </NoticeScope>
  )
}

function ContextMenus() {
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null)
  const [last, setLast] = useState('Nothing yet.')
  return (
    <Stack gap={2}>
      <div className="rounded-md border border-dashed border-neutral-300 p-4 text-sm"
        onContextMenu={(e) => { e.preventDefault(); setMenu({ x: e.clientX, y: e.clientY }) }}>
        Right-click here: order <span className="font-mono">SO-10482</span>, Blue Harbor Market
      </div>
      <Text size="sm" tone="muted">Last chosen: {last}</Text>
      {menu && (
        <ContextMenuAt x={menu.x} y={menu.y} label="Order SO-10482" onClose={() => setMenu(null)} items={[
          { label: 'Open', onSelect: () => setLast('Open') },
          { label: 'Copy order number', hint: 'SO-10482', onSelect: () => setLast('Copy order number') },
          { label: 'Cancel order', separated: true, disabled: true, disabledReason: 'It is already invoiced.', onSelect: () => undefined },
        ]} />
      )}
    </Stack>
  )
}

function DownloadButtons() {
  return (
    <NoticeScope>
      <Cluster>
        <DownloadButton onAction={async () => { await wait(600); saveFile(ordersFile()) }}>December orders (CSV)</DownloadButton>
        <DownloadButton onAction={async () => { await wait(600); throw new Error('the export is still being prepared') }}>
          Statement (fails)
        </DownloadButton>
        <DownloadButton onAction={works} disabled disabledReason="The invoice is not posted yet.">Invoice PDF</DownloadButton>
      </Cluster>
    </NoticeScope>
  )
}

function ViewFileButtons() {
  return (
    <Cluster>
      <ViewFileButton source={ORDERS_SOURCE}>December orders</ViewFileButton>
      <ViewFileButton source={NOTE_SOURCE}>Packing note</ViewFileButton>
      <ViewFileButton source={DOCUMENT_SOURCE} data-sample-pdf>Sample purchase order (PDF)</ViewFileButton>
    </Cluster>
  )
}

function FileViewers() {
  const [source, setSource] = useState<FileSource | null>(null)
  return (
    <>
      <Cluster>
        <Button variant="secondary" onClick={() => setSource(NOTE_SOURCE)}>Open packing note</Button>
        <Button variant="secondary" onClick={() => setSource(MISSING_SOURCE)}>Open a missing invoice</Button>
      </Cluster>
      <FileViewer source={source} onClose={() => setSource(null)} />
    </>
  )
}

export const actions: GallerySection = {
  id: 'actions',
  title: 'Actions, dialogs and menus',
  intro: 'What a person does on a page: buttons that run an action once and say how it went, confirms and questions, '
    + 'dialogs and forms in dialogs, menus, and files to look at or download.',
  shows: [
    'Button', 'IconButton', 'ActionButton', 'ActionBar', 'ConfirmAction', 'AskHost', 'AlertDialog', 'AlertDialogAction',
    'AlertDialogCancel', 'Dialog', 'FormDialog', 'Popover', 'Collapsible', 'Tabs', 'Toolbar', 'RowActions',
    'ContextMenuAt', 'DownloadButton', 'ViewFileButton', 'FileViewer',
  ],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="Button" use="Any plain button: a variant for its weight (primary, secondary, destructive, ghost), a size for its place">
        <Buttons />
      </Sample>
      <Sample name="IconButton" use="A compact icon-only button in a row or a header: the label is its tooltip; pending spins">
        <IconButtons />
      </Sample>
      <Sample name="ActionButton" use="A button that runs an action: never twice, busy while it runs, the result in the status row">
        <ActionButtons />
      </Sample>
      <Sample name="ActionBar" use="A form's or record's main buttons (Save / Cancel): a bar at the bottom on a phone, a row at the end above">
        <ActionBars />
      </Sample>
      <Sample name="ConfirmAction" use="Asks before an action that sends or changes something; destructive ones interrupt, a reason can be required">
        <ConfirmActions />
      </Sample>
      <Sample name="AskHost" use="Mounted once at the app root: shows the yes/no questions any code puts with await ask({...})">
        <AskHostDemo />
      </Sample>
      <Sample name="AlertDialog" use="A confirm that interrupts, built by hand (ConfirmAction uses it for a destructive confirm)">
        <AlertDialogs />
      </Sample>
      <Sample name="AlertDialogAction" use="The AlertDialog's confirming button (closes it): wrap a Button with asChild">
        <Text size="sm" tone="muted">Used in the AlertDialog sample above: the red Delete button.</Text>
      </Sample>
      <Sample name="AlertDialogCancel" use="The AlertDialog's Cancel: it takes the focus when the dialog opens">
        <Text size="sm" tone="muted">Used in the AlertDialog sample above: the Cancel button.</Text>
      </Sample>
      <Sample name="Dialog" use="A centred modal for something to read or look at; a form goes in FormDialog">
        <Dialogs />
      </Sample>
      <Sample name="FormDialog" use="THE dialog with a form: SchemaForm inside, failures said in it, closing asks about unsaved input">
        <FormDialogs />
      </Sample>
      <Sample name="Popover" use="A small panel of facts or controls next to its trigger">
        <Popovers />
      </Sample>
      <Sample name="Collapsible" use="A titled part that opens and closes: long text, a raw message, details">
        <Collapsibles />
      </Sample>
      <Sample name="Tabs" use="Sections of one record, with counts and an attention dot">
        <TabsDemo />
      </Sample>
      <Sample name="Toolbar" use="A row of actions that fits its box: marked items move into More when it is narrow">
        <Toolbars />
      </Sample>
      <Sample name="RowActions" use="A row's actions as icon buttons: spinning while running, a confirm where asked, greyed with why">
        <RowActionsDemo />
      </Sample>
      <Sample name="ContextMenuAt" use="A menu opened where the pointer is (a right click on a link or a row)">
        <ContextMenus />
      </Sample>
      <Sample name="DownloadButton" use="A file to save: an ActionButton with the download icon; a failure says Download failed">
        <DownloadButtons />
      </Sample>
      <Sample name="ViewFileButton" use="A file's button that opens it in the viewer (look first, then Download or Print). The purchase order is a real PDF from the server: the base's document layout (logo header, cards, a table that runs onto a second page with its head repeated, totals, Page n of m, Chinese text in an embedded font, every value escaped) on made-up data">
        <ViewFileButtons />
      </Sample>
      <Sample name="FileViewer" use="The viewer itself, opened from code: a PDF, an image or text, with Download and Print">
        <FileViewers />
      </Sample>
    </Stack>
  ),
}
