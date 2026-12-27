import { useState } from 'react'
import { z } from 'zod'
import { BooleanCell, CrudPage, ExplainDialog, RecordActionDialog, Stack, columnsOf, defineActions, deleteAction, useStepActions, type ColumnDef, type FieldSpec, type ActionHost } from '@uniops/base-ui'
import { identity } from '../api'
import { contactsClient, findOwners, type ContactCreate, type ContactRead, type ContactUpdate } from './contactsApi'
import { ContactStatus, ContactStatusHistory, StatusCell } from './ContactStatus'

const col = columnsOf<ContactRead>()
const optional = (max: number) => z.string().trim().max(max).nullable().optional()
const schema = z.object({
  name: z.string().trim().min(1, 'Required').max(255),
  email: z.string().trim().email('This is not a valid email address').max(255),
  phone: optional(100),
  company: optional(255),
  city: optional(100),
  active: z.boolean(),
})
const fields: FieldSpec[] = [
  { name: 'name', label: 'Name', required: true },
  { name: 'email', label: 'Email', required: true, noun: 'email address' },
  { name: 'phone', label: 'Phone' },
  { name: 'company', label: 'Company' },
  { name: 'city', label: 'City' },
  { name: 'active', label: 'Enabled', type: 'checkbox', hint: 'Off: the record is not used and its status cannot change.' },
]
/** The contact fields a role may hide or lock (the backend's access_fields): offered in "why". */
const ACCESS_FIELDS = fields.filter((f) => ['phone', 'email', 'company', 'city'].includes(f.name))
const columns: ColumnDef<ContactRead, unknown>[] = [
  col.text('name', 'Name'),
  col.text('email', 'Email'),
  { accessorKey: 'phone', header: 'Phone', cell: ({ row }) => row.original.phone ?? '—' },
  { accessorKey: 'company', header: 'Company', cell: ({ row }) => row.original.company ?? '—' },
  { accessorKey: 'city', header: 'City', cell: ({ row }) => row.original.city ?? '—' },
  { id: 'owner_name', header: 'Owner', enableSorting: false, cell: ({ row }) => row.original.owner_name ?? '—' },
  { id: 'org_unit_name', header: 'Unit', enableSorting: false, cell: ({ row }) => row.original.org_unit_name ?? '—' },
  { accessorKey: 'status', header: 'Status', meta: { card: 'badge' }, cell: ({ row }) => <StatusCell row={row.original} /> },
  { accessorKey: 'active', header: 'Enabled', cell: ({ row }) => <BooleanCell value={row.original.active} /> },
]
// UX round 4 M6: one harmless action on selected contacts; the server judges each one (its rows and fields rules)
const ACTIONS = defineActions<ContactRead>([{
  id: 'set_city', label: 'Set city', permission: 'contacts.manage', scope: 'group', placement: ['bulk'],
  input: { schema: z.object({ city: z.string().trim().max(100) }), fields: [{ name: 'city', label: 'City' }], defaults: () => ({ city: '' }),
    toBody: (v) => ({ city: String(v.city ?? '').trim() || null }) },
  will: (n) => `${n} will get the new city`, done: (n) => `City set on ${n}`,
}, {
  // tasks (docs/design/tasks.md §7): a contact without an owner asks the Contacts manager for one; setting it closes
  // that task
  id: 'set_owner', label: 'Set owner', permission: 'contacts.manage', scope: 'group', placement: ['row', 'bulk'],
  input: { schema: z.object({ owner_id: z.string().min(1, 'Choose who looks after it') }),
    fields: [{ name: 'owner_id', label: 'Owner', type: 'reference', loadOptions: findOwners, placeholder: 'Type a name…', required: true, emptyMessage: 'Choose who looks after it',
      hint: 'An active person. A contact with an owner no longer asks the Contacts manager for one.' }],
    defaults: () => ({ owner_id: '' }), toBody: (v) => ({ owner_id: String(v.owner_id) }) },
  will: (n) => `${n} will get this owner`, done: (n) => `Owner set on ${n}`,
},
// deleting for good (contacts.delete): the administrator's starting set; anyone else once an administrator gives it
deleteAction<ContactRead>({ one: 'contact', many: 'contacts' }, 'contacts.delete')])
const SET_OWNER = ACTIONS.find((a) => a.id === 'set_owner')!
// the open contact's "Set owner…" (its ⋯): the same action, run on that one contact
const ownerHost: ActionHost<ContactRead> = { run: contactsClient.action, name: (r) => r.name }
const empty = { name: '', email: '', phone: '', company: '', city: '', active: true }
const blankToNull = (r: ContactRead) => ({ ...r, phone: r.phone ?? '', company: r.company ?? '', city: r.city ?? '' })

/** Contacts: the demo's first module page, everything from the base's CrudPage; "Who can see this?" in a contact's
 *  ⋯ (the base's ExplainDialog). */
export default function ContactsPage() {
  const steps = useStepActions<ContactRead>(contactsClient)  // its workflow's steps, on selected contacts too
  const [explain, setExplain] = useState<ContactRead | null>(null)
  const [owning, setOwning] = useState<ContactRead | null>(null)
  return (
    <>
    <CrudPage<ContactRead, ContactCreate, ContactUpdate>
      title="Contacts" singular="contact"
      client={contactsClient} columns={columns}
      writePermission="contacts.manage" createSchema={schema} updateSchema={schema} fields={fields}
      emptyValues={empty} toFormValues={blankToNull}
      csvImport actions={[...steps, ...ACTIONS]}
      errorMessages={{ 'contact.email_taken': 'A contact with this email already exists.' }}
      recordTitle={(r) => r.name}
      recordSubtitle={(r) => r.email}
      deactivateLabel="Disable" inactiveLabel="Disabled"
      // the status and its steps above the form, its history on a tab of its own (the form never carries the status)
      detailTabs={(r, details) => [
        { ...details, render: () => <Stack gap={4}><ContactStatus row={r} />{details.render()}</Stack> },
        { id: 'status', label: 'Status changes', render: () => <ContactStatusHistory row={r} /> },
      ]}
      recordMore={(r) => [{ label: 'Set owner…', permission: 'contacts.manage', opensDialog: true,
        hint: 'Who looks after this contact', onSelect: () => setOwning(r) }, { label: 'Who can see this?…', permission: 'identity.data_rules.read', opensDialog: true,
        hint: "Why a person can or can't see, edit or export it", onSelect: () => setExplain(r) }]}
    />
    {owning && <RecordActionDialog action={SET_OWNER} one host={ownerHost} open target={{ rows: [owning] }}
      onOpenChange={(o) => { if (!o) setOwning(null) }} />}
    {explain && <ExplainDialog client={identity} recordType="contacts.contact" recordId={explain.id} recordName={explain.name}
      fields={ACCESS_FIELDS}
      onOpenChange={(o) => { if (!o) setExplain(null) }} />}
    </>
  )
}
