import { useState } from 'react'
import { z } from 'zod'
import {
  AddressView, Autocomplete, AutoGrid, Button, Checkbox, DateInput, DateRangeField, DateTimeInput, FacetFilter, FilePicker,
  FormField, FormSheet, MasterDetailForm, MultiChoice, MultiSelect, numberColumn, RadioList, readColumn, SchemaForm, Select, Stack, Text, textColumn,
  Textarea, type DateRangeValue, type FieldSpec, type MultiOption,
} from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

// Synthetic business data: companies, contacts, products. No network: every "server" here is in memory.

const COMPANIES = [
  { value: 'ACME', label: 'Acme Wholesale', hint: 'Toronto, ON' },
  { value: 'NORTH', label: 'Northwind Traders', hint: 'Vancouver, BC' },
  { value: 'BLUE', label: 'Bluebird Grocers', hint: 'Montreal, QC' },
  { value: 'MAPLE', label: 'Maple Leaf Foods Co.', hint: 'Calgary, AB' },
  { value: 'HARBR', label: 'Harbour Pharmacy', hint: 'Halifax, NS' },
]

/** A list endpoint's ?search=, in memory, answering after a short wait as a server would. */
const searchCompanies = (query: string) => new Promise<typeof COMPANIES>((resolve) => {
  const q = query.trim().toLowerCase()
  setTimeout(() => resolve(COMPANIES.filter((c) => !q || c.label.toLowerCase().includes(q) || c.value.toLowerCase().includes(q))), 150)
})

const TAGS: MultiOption[] = [
  { value: 'wholesale', label: 'Wholesale' },
  { value: 'retail', label: 'Retail' },
  { value: 'edi', label: 'EDI partner', hint: 'orders by 850' },
  { value: 'net30', label: 'Net 30' },
  { value: 'key', label: 'Key account' },
]

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms))
/** The shape a server's refusal of one field has: the form puts its message next to that field. */
const fieldRefusal = (field: string, message: string) => Object.assign(new Error(message), { body: { error: { code: 'contact.duplicate', message, details: { field } } } })
const TAKEN_EMAIL = 'orders@acme.example'

function Said({ text }: { text: string | null }) {
  return text ? <Text size="sm" tone="muted">{text}</Text> : null
}

function FormFieldSample() {
  const [reference, setReference] = useState('Back order from PO-88412')
  const [deliverBy, setDeliverBy] = useState('')
  return (
    <AutoGrid min="14rem">
      <FormField label="Order note" htmlFor="g-ff-note" hint="Printed on the packing slip">
        <Textarea id="g-ff-note" rows={2} value={reference} onChange={(e) => setReference(e.target.value)} />
      </FormField>
      <FormField label="Deliver by" required htmlFor="g-ff-date" error={deliverBy ? undefined : 'Enter a delivery date'}>
        <DateInput id="g-ff-date" aria-invalid={!deliverBy} value={deliverBy} onChange={(e) => setDeliverBy(e.target.value)} />
      </FormField>
    </AutoGrid>
  )
}

function CheckboxSample() {
  const [taxExempt, setTaxExempt] = useState(false)
  const [newsletter, setNewsletter] = useState(true)
  return (
    <Stack gap={2}>
      <Checkbox label="Tax exempt" checked={taxExempt} onCheckedChange={setTaxExempt} />
      <Checkbox label="Send the monthly price list" checked={newsletter} onCheckedChange={setNewsletter} />
      <Checkbox label="Some lines selected (indeterminate)" checked="indeterminate" onCheckedChange={() => {}} />
      <Checkbox label="Credit hold (set by Finance)" checked={false} disabled onCheckedChange={() => {}} />
    </Stack>
  )
}

function TextareaSample() {
  const [note, setNote] = useState('Deliver to the side door. Call 30 minutes before arrival.')
  return (
    <FormField label="Delivery instructions" htmlFor="g-ta" hint={`${note.length} / 500 characters`}>
      <Textarea id="g-ta" rows={3} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} />
    </FormField>
  )
}

function AutocompleteSample() {
  const [company, setCompany] = useState<string | null>('NORTH')
  return (
    <Stack gap={2}>
      <FormField label="Bill-to company" htmlFor="g-ac">
        <Autocomplete id="g-ac" value={company} onChange={(v) => setCompany(v)} loadOptions={searchCompanies} placeholder="Search companies…" />
      </FormField>
      <Said text={`value: ${company ?? 'null'}`} />
    </Stack>
  )
}

function MultiSelectSample() {
  const [tags, setTags] = useState<string[]>(['wholesale', 'net30'])
  return (
    <Stack gap={2}>
      <MultiSelect label="Customer tags" options={TAGS} values={tags} onChange={setTags} placeholder="Add a tag…" />
      <Said text={`values: [${tags.join(', ')}]`} />
    </Stack>
  )
}

function SelectSample() {
  const [company, setCompany] = useState<string | null>('NORTH')
  return (
    <Stack gap={2}>
      <Select aria-label="Company" options={COMPANIES} value={company} onChange={setCompany} emptyLabel="— none —" />
      <Said text={`value: ${company ?? 'null'}`} />
    </Stack>
  )
}

function MultiChoiceSample() {
  const [channels, setChannels] = useState<string[]>(['email'])
  const [regions, setRegions] = useState<string[]>(['on', 'qc'])
  const CHANNELS = [{ value: 'email', label: 'Email' }, { value: 'phone', label: 'Phone' }, { value: 'sms', label: 'SMS' }]
  const REGIONS = [{ value: 'on', label: 'Ontario' }, { value: 'qc', label: 'Quebec' }, { value: 'bc', label: 'British Columbia' }, { value: 'ab', label: 'Alberta' }]
  return (
    <AutoGrid min="16rem">
      <Stack gap={1}>
        <Text size="sm" weight="medium">display="checkboxes"</Text>
        <MultiChoice label="Contact by" display="checkboxes" options={CHANNELS} values={channels} onChange={setChannels} />
      </Stack>
      <Stack gap={1}>
        <Text size="sm" weight="medium">display="dropdown" (default)</Text>
        <MultiChoice label="Sales regions" options={REGIONS} values={regions} onChange={setRegions} />
      </Stack>
    </AutoGrid>
  )
}

function RadioListSample() {
  const [ship, setShip] = useState('whole')
  return (
    <RadioList label="If part of the order is out of stock" value={ship} onChange={setShip} options={[
      { value: 'whole', label: 'Wait for the whole order', note: 'One delivery, when everything is in.' },
      { value: 'part', label: 'Send what there is', note: 'The rest follows by itself; delivery is charged once.' },
    ]} />
  )
}

function DateInputSample() {
  const [due, setDue] = useState('2026-12-31')  // a date-only value stays a "YYYY-MM-DD" string
  return (
    <Stack gap={2}>
      <FormField label="Invoice due" htmlFor="g-di"><DateInput id="g-di" value={due} onChange={(e) => setDue(e.target.value)} /></FormField>
      <Said text={`value: "${due}"`} />
    </Stack>
  )
}

function DateTimeInputSample() {
  const [pickup, setPickup] = useState<string | null>('2026-12-15T19:30:00.000Z')
  return (
    <Stack gap={2}>
      <FormField label="Carrier pickup" htmlFor="g-dti"><DateTimeInput id="g-dti" value={pickup} onChange={setPickup} /></FormField>
      <Said text={`value (ISO, UTC): ${pickup ?? 'null'}`} />
    </Stack>
  )
}

function DateRangeSample() {
  const [range, setRange] = useState<DateRangeValue>({ from: '2026-12-01', to: '2026-12-14' })
  return (
    <Stack gap={2}>
      <DateRangeField label="Order date" value={range} onChange={setRange} />
      <Said text={`value: { from: ${range.from ?? 'null'}, to: ${range.to ?? 'null'} }`} />
    </Stack>
  )
}

function FilePickerSample() {
  const [file, setFile] = useState<File | null>(null)
  return (
    <Stack gap={2}>
      <div><FilePicker label="Price list CSV" accept=".csv,text/csv" onFile={setFile}>Import price list…</FilePicker></div>
      <Said text={file ? `Chosen: ${file.name} (${file.size.toLocaleString()} bytes)` : 'No file chosen yet'} />
    </Stack>
  )
}

function FacetFilterSample() {
  const [status, setStatus] = useState<string[]>(['Open'])
  return (
    <Stack gap={2}>
      <div>
        <FacetFilter title="Status" selected={status} onChange={setStatus}
          options={[{ value: 'Open', count: 42 }, { value: 'Shipped', count: 318 }, { value: 'On hold', count: 3 }, { value: 'Cancelled', count: 12 }]} />
      </div>
      <Said text={`filter: status in [${status.join(', ')}]`} />
    </Stack>
  )
}

// SchemaForm: a contact's settings, from a zod schema and field specs.
const contactSchema = z.object({
  name: z.string().trim().min(1, 'Enter the contact name'),
  email: z.email('Enter a valid email address'),
  company: z.string().nullable(),
  role: z.string().min(1, 'Choose a role'),
  credit_limit: z.number().min(0, 'Cannot be negative').nullable(),
  active: z.boolean(),
})
const contactFields: FieldSpec[] = [
  { name: 'name', label: 'Name', required: true, section: 'Contact' },
  { name: 'email', label: 'Email', type: 'email', required: true, section: 'Contact', hint: `${TAKEN_EMAIL} is already used: save to see the server's refusal` },
  { name: 'company', label: 'Company', type: 'reference', loadOptions: searchCompanies, section: 'Contact' },
  { name: 'role', label: 'Role', type: 'select', required: true, section: 'Contact',
    options: [{ value: 'buyer', label: 'Buyer' }, { value: 'ap', label: 'Accounts payable' }, { value: 'receiving', label: 'Receiving' }] },
  { name: 'credit_limit', label: 'Credit limit (CAD)', type: 'number', section: 'Terms' },
  { name: 'active', label: 'Active', type: 'checkbox', section: 'Terms' },
]
const contactDefaults = { name: '', email: TAKEN_EMAIL, company: 'ACME', role: 'buyer', credit_limit: 25000, active: true }

/** The in-memory save: half a second, then a refusal for a duplicate email, else saved. */
async function saveContact(values: Record<string, unknown>) {
  await wait(500)
  if (values.email === TAKEN_EMAIL) throw fieldRefusal('email', 'Another contact already uses this email')
  return values
}

function SchemaFormSample() {
  const [saved, setSaved] = useState<string | null>(null)
  return (
    <Stack gap={2}>
      <Text size="sm" tone="muted">Press Save as it is: the empty name is refused by the schema, then the email by the "server".</Text>
      <SchemaForm schema={contactSchema} fields={contactFields} defaultValues={contactDefaults} submitLabel="Save contact"
        onSubmit={async (v) => { await saveContact(v); setSaved(`Saved ${String(v.name)} <${String(v.email)}>`) }} />
      <Said text={saved} />
    </Stack>
  )
}

// MasterDetailForm: a manual order, its header and its lines.
interface OrderLine { sku: string; qty: string; price: string }
const orderSchema = z.object({
  customer: z.string({ error: 'Choose a customer' }).min(1, 'Choose a customer'),
  po_number: z.string().trim().min(1, 'Enter the customer PO number'),
  ship_by: z.string().min(1, 'Enter a ship-by date'),
})
const orderFields: FieldSpec[] = [
  { name: 'customer', label: 'Customer', type: 'reference', loadOptions: searchCompanies, required: true },
  { name: 'po_number', label: 'Customer PO', required: true, placeholder: 'e.g. PO-88412' },
  { name: 'ship_by', label: 'Ship by', type: 'date', required: true },
]
const money = (n: number) => n.toLocaleString('en-CA', { style: 'currency', currency: 'CAD' })
const lineTotal = (l: OrderLine) => (Number(l.qty) || 0) * (Number(l.price) || 0)

function MasterDetailSample() {
  const [saved, setSaved] = useState<string | null>(null)
  return (
    <Stack gap={2}>
      <Text size="sm" tone="muted">The second line has no quantity: its row says so and Save waits. The PO number is checked on Save.</Text>
      <MasterDetailForm<OrderLine>
        schema={orderSchema} fields={orderFields} defaultValues={{ customer: 'BLUE', po_number: '', ship_by: '2026-12-18' }}
        submitLabel="Create order"
        lines={{
          label: 'Order lines',
          initial: [{ sku: 'CF-1001', qty: '24', price: '18.50' }, { sku: 'CF-2040', qty: '', price: '42.00' }],
          add: () => ({ sku: '', qty: '', price: '' }), addLabel: 'Add line', removable: true,
          columns: [
            textColumn<OrderLine>('sku', 'SKU', { label: (_, i) => `SKU ${i + 1}`, get: (l) => l.sku, set: (v) => ({ sku: v }) }),
            numberColumn<OrderLine>('qty', 'Qty', { label: (_, i) => `Quantity ${i + 1}`, get: (l) => l.qty, set: (v) => ({ qty: v }), min: 1 }),
            numberColumn<OrderLine>('price', 'Unit price', { label: (_, i) => `Unit price ${i + 1}`, get: (l) => l.price, set: (v) => ({ price: v }), min: 0 }),
            readColumn<OrderLine>('total', 'Line total', (l) => money(lineTotal(l)), false),
          ],
          problem: (l) => (!l.sku.trim() ? 'Enter a SKU' : Number(l.qty) > 0 ? null : 'Enter a quantity'),
        }}
        preview={({ lines }) => <Text weight="medium" nums>Order total: {money(lines.reduce((s, l) => s + lineTotal(l), 0))}</Text>}
        onSubmit={async (v, lines) => { await wait(500); setSaved(`Created order for ${String(v.customer)}, PO ${String(v.po_number)}, ${lines.length} lines`) }}
      />
      <Said text={saved} />
    </Stack>
  )
}

// FormSheet: an edit that is not a record's detail, in the standard side sheet.
const termsSchema = z.object({
  payment_terms: z.string().min(1, 'Choose payment terms'),
  discount_pct: z.number({ error: 'Enter a discount' }).min(0, 'Cannot be negative').max(15, 'At most 15% without approval'),
  note: z.string().nullable(),
})
const termsFields: FieldSpec[] = [
  { name: 'payment_terms', label: 'Payment terms', type: 'segmented', required: true,
    options: [{ value: 'cod', label: 'COD' }, { value: 'net15', label: 'Net 15' }, { value: 'net30', label: 'Net 30' }] },
  { name: 'discount_pct', label: 'Volume discount (%)', type: 'number', required: true, hint: 'Set to 20 and save to see the field error' },
  { name: 'note', label: 'Note for the account', type: 'textarea' },
]

function FormSheetSample() {
  const [open, setOpen] = useState(false)
  const [terms, setTerms] = useState<Record<string, unknown>>({ payment_terms: 'net30', discount_pct: 20, note: '' })
  return (
    <Stack gap={2}>
      <div><Button variant="secondary" size="sm" onClick={() => setOpen(true)}>Edit terms for Acme Wholesale</Button></div>
      <Said text={`Current: ${String(terms.payment_terms)}, ${String(terms.discount_pct)}% discount`} />
      <FormSheet open={open} onOpenChange={setOpen} title="Customer terms" description="Acme Wholesale (ACME)">
        <SchemaForm schema={termsSchema} fields={termsFields} defaultValues={terms} submitLabel="Save terms" onCancel={() => setOpen(false)}
          onSubmit={async (v) => { await wait(500); setTerms(v) }} after={() => setOpen(false)} />
      </FormSheet>
    </Stack>
  )
}

function AddressViewSample() {
  return (
    <AutoGrid min="14rem">
      <Stack gap={1}>
        <Text size="sm" weight="medium">Ship to</Text>
        <AddressView note="Dock 4, receiving 7am to 3pm" value={{
          company: 'Bluebird Grocers DC', attention: 'Receiving', address1: '2200 Rue Sainte-Catherine O', address2: 'Unit 12',
          city: 'Montreal', province_code: 'QC', zip: 'H3H 1M7', country: 'Canada', phone: '+1 514 555 0147',
        }} />
      </Stack>
      <Stack gap={1}>
        <Text size="sm" weight="medium">Bill to (none given)</Text>
        <AddressView value={null} />
      </Stack>
    </AutoGrid>
  )
}

export const forms: GallerySection = {
  id: 'forms',
  title: 'Forms and inputs',
  intro: 'The fields a person types into, and the forms built from them: a settings form from a schema, a record with lines, '
    + 'a form in a side sheet. Errors sit next to their field, whether the schema or the server found them.',
  shows: [
    'FormField', 'Checkbox', 'Textarea', 'Autocomplete', 'Select', 'MultiSelect', 'MultiChoice', 'RadioList', 'DateInput', 'DateTimeInput', 'DateRangeField',
    'FilePicker', 'FacetFilter', 'SchemaForm', 'MasterDetailForm', 'FormSheet', 'AddressView',
  ],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="FormField" use="Every hand-built field: its label, required mark, hint and error"><FormFieldSample /></Sample>
      <Sample name="Checkbox" use="A yes/no setting or a row's selection; indeterminate for a partly chosen group"><CheckboxSample /></Sample>
      <Sample name="Textarea" use="A note or instructions longer than one line"><TextareaSample /></Sample>
      <Sample name="Autocomplete" use="Choosing another record (a customer, an item) from a searchable list"><AutocompleteSample /></Sample>
      <Sample name="Select" use="One value from a short, known list (a status, a company); emptyLabel adds a way to clear it"><SelectSample /></Sample>
      <Sample name="MultiSelect" use="Several values from a longer list, shown as tags in the box"><MultiSelectSample /></Sample>
      <Sample name="MultiChoice" use="Several values from a known list: tags by default, checkboxes when all should stay in view"><MultiChoiceSample /></Sample>
      <Sample name="RadioList" use="One of a few choices that need explaining: each on its own line with a note. Short ones without notes sit side by side instead (yes / no, a mode)"><RadioListSample /></Sample>
      <Sample name="DateInput" use='A date-only value (a due date), kept as a "YYYY-MM-DD" string'><DateInputSample /></Sample>
      <Sample name="DateTimeInput" use="A moment (a pickup time): typed in local time, stored as ISO"><DateTimeInputSample /></Sample>
      <Sample name="DateRangeField" use="A list's date filter: from and to, as plain dates"><DateRangeSample /></Sample>
      <Sample name="FilePicker" use="An import or an upload: the button that opens the file chooser"><FilePickerSample /></Sample>
      <Sample name="FacetFilter" use="A list's toolbar filter on one field's values, with their counts"><FacetFilterSample /></Sample>
      <Sample name="SchemaForm" use="A settings or create form generated from a zod schema and field specs"><SchemaFormSample /></Sample>
      <Sample name="MasterDetailForm" use="A record with lines (an order, an invoice): header fields, editable lines, one submit"><MasterDetailSample /></Sample>
      <Sample name="FormSheet" use="A form in the standard side sheet, for an edit that is not a record's detail"><FormSheetSample /></Sample>
      <Sample name="AddressView" use="An address shown as its lines in a record (ship to, bill to)"><AddressViewSample /></Sample>
    </Stack>
  ),
}
