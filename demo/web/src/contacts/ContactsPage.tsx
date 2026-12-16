import { useState } from 'react'
import { z } from 'zod'
import { Badge, CrudPage, ExplainDialog, columnsOf, defineActions, type ColumnDef, type FieldSpec } from '@uniops/base-ui'
import { identity } from '../api'
import { contactsClient, type ContactCreate, type ContactRead, type ContactUpdate } from './contactsApi'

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
  { name: 'active', label: 'Active', type: 'checkbox' },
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
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Badge variant={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Inactive'}</Badge> },
]
// UX round 4 M6: one harmless action on selected contacts; the server judges each one (its rows and fields rules)
const ACTIONS = defineActions<ContactRead>([{
  id: 'set_city', label: 'Set city', permission: 'contacts.manage', scope: 'group', placement: ['bulk'],
  input: { schema: z.object({ city: z.string().trim().max(100) }), fields: [{ name: 'city', label: 'City' }], defaults: () => ({ city: '' }),
    toBody: (v) => ({ city: String(v.city ?? '').trim() || null }) },
  will: (n) => `${n} will get the new city`, done: (n) => `City set on ${n}`,
}])
const empty = { name: '', email: '', phone: '', company: '', city: '', active: true }
const blankToNull = (r: ContactRead) => ({ ...r, phone: r.phone ?? '', company: r.company ?? '', city: r.city ?? '' })

/** Contacts: the demo's first module page, everything from the base's CrudPage; "Who can see this?" in a contact's
 *  ⋯ (the base's ExplainDialog). */
export default function ContactsPage() {
  const [explain, setExplain] = useState<ContactRead | null>(null)
  return (
    <>
    <CrudPage<ContactRead, ContactCreate, ContactUpdate>
      title="Contacts" singular="contact"
      client={contactsClient} columns={columns}
      writePermission="contacts.manage" createSchema={schema} updateSchema={schema} fields={fields}
      emptyValues={empty} toFormValues={blankToNull}
      csvImport actions={ACTIONS}
      errorMessages={{ 'contact.email_taken': 'A contact with this email already exists.' }}
      recordTitle={(r) => r.name}
      recordSubtitle={(r) => r.email}
      recordMore={(r) => [{ label: 'Who can see this?…', permission: 'identity.data_rules.read', opensDialog: true,
        hint: "Why a person can or can't see, edit or export it", onSelect: () => setExplain(r) }]}
    />
    {explain && <ExplainDialog client={identity} recordType="contacts.contact" recordId={explain.id} recordName={explain.name}
      fields={ACCESS_FIELDS}
      onOpenChange={(o) => { if (!o) setExplain(null) }} />}
    </>
  )
}
