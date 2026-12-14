// The component gallery: every shared component, live, in the states a reviewer needs to see. It imports the
// library's public entry only, so what is shown here is what an app gets.
import {
  Button, ChoiceField, DataTable, defineListExtension, Dialog, extendPlacement, InputField, Link, ListPage, ListView, MessagesProvider, Notice, PageHeader, PickerDialog, RecordActions, RecordDetails, RecordForm, RecordHistory, RecordLines, RecordView, RefPicker, RouterProvider,
  Search, TextField, useRecord, useRelated, type RefValue, type RowActionProps, type SortDescriptor,
} from '@platform/web'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'

import { catalogCategory } from '../app/gen/catalog.category.gen'
import { requestsRequest } from '../app/gen/requests.request.gen'
import { salesCustomer } from '../app/gen/sales.customer.gen'
import type { CategoryDto } from '../app/gen/types.gen'
import { MESSAGES } from '../app/messages'
import {
  emptyPlacement, failedPlacement, filteredPlacement, loadingPlacement, openPagePlacement, pagePlacement, panelPlacement, pickerPlacement, requestApi, sampleForm, sampleNoteForm, sampleNotes,
  sampleCustomer, sampleRecord, sampleRequestForm,
} from './sample'

/** One state of a component. Its own query cache: two samples of one resource must not answer for each other. */
function Demo({ name, note, level: H = 'h3', children }: { name: string; note?: string; level?: 'h2' | 'h3'; children: ReactNode }) {
  const [qc] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } }))
  return (
    <div className="g-demo">
      <H>{name}</H>
      {note ? <p className="g-note">{note}</p> : null}
      <div className="g-stage"><QueryClientProvider client={qc}>{children}</QueryClientProvider></div>
    </div>
  )
}

const TOKENS = [['--c-text', 'Text'], ['--c-muted', 'Muted text'], ['--c-border', 'Border'], ['--c-bg', 'Background'],
  ['--c-surface', 'Surface'], ['--c-accent', 'Accent'], ['--c-selected', 'Chosen row'], ['--c-danger', 'Error'], ['--c-success', 'Success']] as const

function Tokens() {
  return (
    <ul className="g-tokens">
      {TOKENS.map(([token, label]) => (
        <li key={token}><span className={`g-swatch ${token.slice(2)}`} /><strong>{label}</strong><code>{token}</code></li>
      ))}
    </ul>
  )
}

function Field(p: { label: string; start?: string; error?: string; required?: boolean; help?: string; disabled?: boolean }) {
  const [v, setV] = useState(p.start ?? '')
  return <TextField name={p.label} label={p.label} value={v} onChange={setV} error={p.error} isRequired={p.required} isDisabled={p.disabled} description={p.help} />
}

function ControlsDemo() {
  const [kind, setKind] = useState('')
  const [from, setFrom] = useState('')
  return (
    <div className="g-row">
      <ChoiceField id="g-choice" label="Active" value={kind} onChange={setKind}
        options={[{ value: '', label: 'Any' }, { value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }]} />
      <InputField id="g-from" label="From" type="date" value={from} onChange={setFrom} />
    </div>
  )
}

function SearchDemo() {
  const [q, setQ] = useState('')
  return <><Search label="Search" value={q} onSubmit={setQ} /><p className="g-note" role="status">{q ? `Searched for “${q}”.` : 'Press Enter to search.'}</p></>
}

interface Part { readonly id: string; readonly name: string; readonly stock: number }
const PARTS: readonly Part[] = [{ id: '1', name: 'Bearing', stock: 12 }, { id: '2', name: 'Gasket', stock: 140 }, { id: '3', name: 'Valve', stock: 3 }]

function TableDemo({ select, rows = PARTS }: { select?: boolean; rows?: readonly Part[] }) {
  const [sort, setSort] = useState<SortDescriptor>({ column: 'name', direction: 'ascending' })
  const [key, setKey] = useState<string | null>(select ? '2' : null)
  const sign = sort.direction === 'ascending' ? 1 : -1
  const sorted = [...rows].sort((a, b) => (sort.column === 'stock' ? a.stock - b.stock : a.name.localeCompare(b.name)) * sign)
  return (
    <DataTable label="Parts" rows={sorted} rowKey={(r) => r.id} sort={sort} onSortChange={setSort} empty="No records."
      {...(select ? { selectedKey: key, onSelectRow: (r: Part) => setKey(r.id) } : {})}
      columns={[{ id: 'name', label: 'Part', sortable: true, isRowHeader: true, render: (r) => r.name },
        { id: 'stock', label: 'In stock', sortable: true, align: 'end', render: (r) => r.stock }]} />
  )
}

function DialogDemo() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button onPress={() => setOpen(true)}>Open dialog</Button>
      <Dialog title="Remove this item?" isOpen={open} onOpenChange={setOpen}>
        <p>You can add it again later.</p>
        <div className="form-actions">
          <Button onPress={() => setOpen(false)}>Remove</Button>
          <Button variant="secondary" onPress={() => setOpen(false)}>Cancel</Button>
        </div>
      </Dialog>
    </>
  )
}

function FormDialogDemo() {
  const [open, setOpen] = useState(false)
  const [saved, setSaved] = useState<string | null>(null)
  return (
    <>
      {saved ? <Notice tone="success">Created {saved}.</Notice> : null}
      <Button onPress={() => setOpen(true)}>New category</Button>
      <Dialog title="New category" isOpen={open} onOpenChange={setOpen}>
        <RecordForm form={sampleForm} mode="create" autoFocus onCancel={() => setOpen(false)} onSaved={(r) => { setSaved(r.name); setOpen(false) }} />
      </Dialog>
    </>
  )
}

function EditFormDemo() {
  const [record, setRecord] = useState(sampleRecord)
  return (
    <>
      {record.version > 1 ? <Notice tone="success">Saved.</Notice> : null}
      <RecordForm key={record.version} form={sampleForm} mode="update" record={record} onSaved={setRecord} />
    </>
  )
}

function PickerDemo() {
  const [first, setFirst] = useState<RefValue | null>({ id: 'sample-9', label: 'Hand tools' })
  const [second, setSecond] = useState<RefValue | null>(null)
  return (
    <>
      <RefPicker placement={pickerPlacement} fixed={{ active: true }} label="Category" value={first} onChange={setFirst} />
      <RefPicker placement={pickerPlacement} fixed={{ active: true }} label="Second category" value={second} onChange={setSecond} isRequired />
      <RefPicker placement={pickerPlacement} fixed={{ active: true }} label="Locked category" value={{ id: 'sample-1', label: 'Beverages' }} onChange={() => {}} isDisabled />
    </>
  )
}

function PickerDialogDemo() {
  const [open, setOpen] = useState(false)
  const [picked, setPicked] = useState<string | null>(null)
  return (
    <>
      <p className="g-note" role="status">{picked ? `Chosen: ${picked}` : 'Nothing chosen yet.'}</p>
      <Button variant="secondary" onPress={() => setOpen(true)}>Open picker</Button>
      <PickerDialog placement={pickerPlacement} fixed={{ active: true }} title="Choose a category" isOpen={open} onOpenChange={setOpen}
        onPick={(r) => setPicked(r.name)} />
    </>
  )
}

function EditSampleNote({ row, close }: RowActionProps<CategoryDto>) {
  const note = useRelated(sampleNotes, row.id)
  if (!note.isSuccess) return <p>Loading…</p>
  const place = note.data ? { mode: 'update' as const, record: note.data } : { mode: 'create' as const, fixed: { categoryId: row.id } }
  return <RecordForm form={sampleNoteForm} {...place} autoFocus onSaved={close} onCancel={close} />
}
const withNotes = extendPlacement(panelPlacement, [defineListExtension(catalogCategory, {
  module: 'notes',
  columns: (list) => list.addAfter('name', { name: 'notes.text', label: 'notes.category_note.text', permission: null, related: sampleNotes, show: 'text' }),
  actions: [{ name: 'notes.edit', label: 'notes.category_note.edit', permission: null, content: EditSampleNote }],
})])

/** A request as its page shows it: a form while it is a draft, then facts and the steps that are allowed. */
function RequestDemo({ id }: { id: 'draft' | 'waiting' | 'mine' }) {
  const record = useRecord(requestsRequest, requestApi, id)
  const [unsaved, setUnsaved] = useState(false)
  if (!record.data) return <p>Loading…</p>
  const r = record.data
  return (
    <>
      <RecordDetails resource={requestsRequest} record={r} fields={r.status === 'draft' ? ['status', 'createdByName']
        : ['status', 'categoryId', 'details', 'createdByName', 'submittedAt', 'decidedByName', 'decisionNote']} />
      {r._allowed?.update ? <RecordForm key={r.version} form={sampleRequestForm} mode="update" record={r} onDirtyChange={setUnsaved} onSaved={() => {}} />
        : <RecordLines resource={requestsRequest} record={r} fields={['description', 'quantity', 'unit']} />}
      <RecordActions resource={requestsRequest} api={requestApi} record={r} unsaved={unsaved} />
      <RecordHistory resource={requestsRequest} api={requestApi} record={r} />
    </>
  )
}

export interface Section { readonly id: string; readonly title: string; readonly about: string; readonly shows: readonly string[]; readonly body: () => ReactNode }

export const SECTIONS: readonly Section[] = [
  { id: 'colours', title: 'Colours and text', about: 'Every component takes its colours from these tokens; changing one changes all of them.', shows: [],
    body: () => <Demo name="Tokens"><Tokens /></Demo> },
  { id: 'buttons', title: 'Buttons and links', about: 'One main action per place; everything else is secondary.', shows: ['Button', 'Link'],
    body: () => <>
      <Demo name="Main and secondary"><div className="g-row"><Button>Save</Button><Button variant="secondary">Cancel</Button></div></Demo>
      <Demo name="Disabled" note="While a request is running, or when the action is not possible."><div className="g-row"><Button isDisabled>Save</Button><Button variant="secondary" isDisabled>Previous</Button></div></Demo>
      <Demo name="Link"><Link href="/sample/link">Open the record</Link></Demo>
    </> },
  { id: 'fields', title: 'Fields', about: 'The space for an error is always reserved, so nothing moves when one appears.', shows: ['TextField', 'RequiredMark', 'Search', 'ChoiceField', 'InputField'],
    body: () => <>
      <Demo name="Normal"><Field label="Name" start="Hand tools" /></Demo>
      <Demo name="With help"><Field label="Code" help="Letters, digits and . _ : - only." /></Demo>
      <Demo name="Disabled"><Field label="Locked name" start="Beverages" disabled /></Demo>
      <Demo name="Required, with an error"><Field label="Required name" required error="Enter a value." /></Demo>
      <Demo name="Search"><SearchDemo /></Demo>
      <Demo name="Compact choice and input" note="Used by the filter bar."><ControlsDemo /></Demo>
    </> },
  { id: 'notices', title: 'Notices', about: 'Read out by screen readers; an error interrupts, the others wait.', shows: ['Notice'],
    body: () => <Demo name="Three tones">
      <Notice tone="info">This page is out of date.</Notice><Notice tone="success">Saved.</Notice><Notice tone="error">The list could not be loaded.</Notice>
    </Demo> },
  { id: 'dialogs', title: 'Dialog', about: 'Focus moves in and returns to the button that opened it. Escape or a click outside closes it.', shows: ['Dialog'],
    body: () => <Demo name="Question"><DialogDemo /></Demo> },
  { id: 'table', title: 'Table', about: 'Arrow keys move between cells; a header sorts.', shows: ['DataTable'],
    body: () => <>
      <Demo name="Sortable"><TableDemo /></Demo>
      <Demo name="Choosing a row" note="Click a row, or press Enter or Space on it."><TableDemo select /></Demo>
      <Demo name="No rows"><TableDemo rows={[]} /></Demo>
    </> },
  { id: 'list', title: 'One list, several places', about: 'The columns, search, sorting and loading are written once. Each place states only what differs.', shows: ['ListView'],
    body: () => <>
      <Demo name="On a page" note="All columns; a row opens the record."><ListView placement={pagePlacement} label="Categories" toolbar={<Button>New category</Button>} /></Demo>
      <Demo name="With a filter bar" note="The fields come from the list definition; only what the server can filter is allowed."><ListView placement={filteredPlacement} label="Filtered categories" /></Demo>
      <Demo name="In a panel" note="Two columns, active records only."><ListView placement={panelPlacement} fixed={{ active: true }} label="Active categories" /></Demo>
      <div className="g-three">
        <Demo name="Loading"><ListView placement={loadingPlacement} label="Loading sample" /></Demo>
        <Demo name="Empty"><ListView placement={emptyPlacement} label="Empty sample" /></Demo>
        <Demo name="Failed"><ListView placement={failedPlacement} label="Failed sample" /></Demo>
      </div>
    </> },
  { id: 'extension', title: 'Added by another module', about: 'The Note column and its button come from a second module. The list\'s own module does not know them, and their data loads after the list in one request.', shows: [],
    body: () => <Demo name="The panel list, extended"><ListView placement={withNotes} fixed={{ active: true }} label="Categories with notes" /></Demo> },
  { id: 'pickers', title: 'Choosing a record', about: 'The same list again, inside a dialog. A row is chosen instead of opened.', shows: ['RefPicker', 'PickerDialog'],
    body: () => <>
      <Demo name="As a field" note="Independent fields with one definition: free, required and disabled."><PickerDemo /></Demo>
      <Demo name="The dialog on its own"><PickerDialogDemo /></Demo>
    </> },
  { id: 'forms', title: 'Forms', about: 'One form definition for the page and the dialog. Try the code CAT-002: the sample server refuses it.', shows: ['RecordForm'],
    body: () => <>
      <Demo name="Edit on a page" note="Only the fields you changed are sent."><EditFormDemo /></Demo>
      <Demo name="Create in a dialog"><FormDialogDemo /></Demo>
    </> },
  { id: 'record', title: 'A record and its steps', about: 'The server says for each record what this person may do now. Every step asks first, because it cannot be taken back. A draft\'s lines are written in its form and saved with it; later they are a table. Below, who changed what and when, newest first.', shows: ['RecordDetails', 'RecordActions', 'RecordLines', 'RecordHistory'],
    body: () => <>
      <Demo name="A draft" note="The writer can still change it. Submitting waits until changes are saved."><RequestDemo id="draft" /></Demo>
      <Demo name="Waiting for a decision" note="Rejecting needs a reason; approving may have one."><RequestDemo id="waiting" /></Demo>
      <Demo name="Waiting, written by you" note="Nobody decides their own request."><RequestDemo id="mine" /></Demo>
      <Demo name="A hidden value" note="Personal values come hidden. Who holds the permission gets a Show button that asks the server, which checks and records it; the value is not kept. The sample has no session, so no button."><RecordDetails resource={salesCustomer} record={sampleCustomer} fields={['name', 'email', 'phone', 'orderCount']} /></Demo>
    </> },
  { id: 'record-view', title: 'A record, opened by its list', about: 'A row opens its record in a sheet beside the list: previous and next (or J and K) go through the rows, the chosen tab is kept, Escape closes it and focus goes back to the row. The same view is the record\'s own page. Its key numbers are tiles; its sections are tabs.',
    shows: ['RecordView', 'Sheet', 'SheetTitle', 'Tabs', 'Facts', 'OpenLink', 'PageHeader'],
    body: () => <>
      <Demo name="A list that opens its record" note="Click a code."><ListView placement={pagePlacement} label="Categories (sheet)" record={(id) => <SampleView id={id} />} /></Demo>
      <Demo name="The same view as a page"><SampleView id={String(sampleRecord.id)} /></Demo>
      <Demo name="A page header"><PageHeader title="Customers" description="Made by their orders; read only." actions={<Button variant="secondary">Export</Button>} /></Demo>
    </> },
  { id: 'page', title: 'A whole page', about: 'Heading, list, and a button that creates, from one line in the app.', shows: ['ListPage'],
    body: () => <Demo name="Categories"><ListPage placement={openPagePlacement} form={sampleForm} newLabel="catalog.category.new" onCreated={() => {}} /></Demo> },
]

/** A record in the standard view: tiles, then tabs. */
function SampleView({ id }: { id: string }) {
  return (
    <RecordView title={`Category ${id.slice(-3)}`} subtitle="Sample record"
      facts={[{ label: 'Orders', value: '1,500' }, { label: 'Net spent', value: '1,267.50', hint: 'CAD' },
        { label: 'Currencies', value: '2', hint: 'more than one', tone: 'warning' }]}
      tabs={[
        { id: 'details', label: 'sales.customer.tab.details', render: () => <RecordDetails resource={catalogCategory} record={sampleRecord} fields={['code', 'name', 'active']} /> },
        { id: 'orders', label: 'sales.customer.orders', count: 3, render: () => <p>Three orders.</p> },
      ]} />
  )
}

/** Phone samples: shown in a 360-pixel frame by phone.html, because the styles answer to the window's width. */
function Phone() {
  return (
    <main className="g-phone">
      <h1>Categories</h1>
      <Demo level="h2" name="Picker"><PickerDemo /></Demo>
      <Demo level="h2" name="Form"><EditFormDemo /></Demo>
      <Demo level="h2" name="List"><ListView placement={pagePlacement} label="Categories" /></Demo>
    </main>
  )
}

export function Gallery({ view, phoneSrc }: { view: 'full' | 'phone'; phoneSrc?: string }) {
  const [opened, setOpened] = useState<string | null>(null)
  return (
    <MessagesProvider messages={MESSAGES}>
      <RouterProvider navigate={(to) => setOpened(to)}>
        {view === 'phone' ? <Phone /> : (
          <>
            <header className="g-head">
              <h1>Component gallery</h1>
              <p>The shared components, live. Records are samples and nothing is saved.</p>
            </header>
            <nav className="g-nav" aria-label="Sections">{[...SECTIONS.map((s) => [s.id, s.title]), ['phone', 'Phone width']].map(([id, title]) => <a key={id} href={`#${id}`}>{title}</a>)}</nav>
            <main className="g-main">
              {SECTIONS.map((s) => (
                <section key={s.id} id={s.id} className="g-section">
                  <h2>{s.title}</h2>
                  <p className="g-about">{s.about}</p>
                  <div className="g-demos">{s.body()}</div>
                </section>
              ))}
              <section id="phone" className="g-section">
                <h2>Phone width</h2>
                <p className="g-about">The picker, the form and the list at 360 pixels. Scroll inside the frame. A narrow list draws each row as a card with every column.</p>
                {phoneSrc ? <iframe className="g-frame" title="Components at phone width" src={phoneSrc} /> : null}
              </section>
            </main>
          </>
        )}
        {opened ? (
          <div className="g-toast"><Notice tone="info">In an app this opens {opened}. <Button variant="secondary" onPress={() => setOpened(null)}>Close</Button></Notice></div>
        ) : null}
      </RouterProvider>
    </MessagesProvider>
  )
}
