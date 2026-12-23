import { z } from 'zod'
import { Mark, CA_PROVINCES, CrudPage, type ColumnDef, type FieldSpec, columnsOf } from '@/platform-ui'
import { partnerOptions } from '../lookups'
import {
  dcRoutingClient, type DcRoutingCreate, type DcRoutingRead, type DcRoutingUpdate,
} from './dcRoutingApi'

const colDcRoutingRead = columnsOf<DcRoutingRead>()

// The shape only: a DC number or a whole address, its province and postal code are checked by the server, its refusal
// shown on the field.
const required = z.string().trim().min(1, 'Required').max(50)
const opt = (max: number) => z.string().trim().max(max).nullable().optional()
const base = {
  dc_number: opt(50), name: opt(255), address1: opt(255), address2: opt(255), city: opt(100), province: opt(10), zip: opt(20),
  country: opt(2), notes: z.string().trim().nullable().optional(), active: z.boolean(),
}
const createSchema = z.object({ partner_code: required, ship_to_gln: required, ...base })
const updateSchema = z.object(base)
const fields: FieldSpec[] = [
  { name: 'partner_code', label: 'Partner', required: true, type: 'reference', loadOptions: partnerOptions },
  { name: 'ship_to_gln', label: 'Location code (GLN)', required: true, hint: "The code the partner's 850 sends for this ship-to or bill-to, exactly as sent." },
  { name: 'dc_number', label: 'DC number', hint: 'Only for a partner that routes by DC (Walmart). Leave empty when the address is enough.' },
  { name: 'name', label: 'Name' },
  { name: 'address1', label: 'Address', hint: 'Used when the 850 has no address. Fill in the address, city, province and postal code together.' },
  { name: 'address2', label: 'Address line 2' },
  { name: 'city', label: 'City' },
  { name: 'province', label: 'Province', hint: `Two letters in Canada: ${CA_PROVINCES.map((p) => p.value).join(', ')}` },
  { name: 'zip', label: 'Postal code', placeholder: 'A1A 1A1' },
  { name: 'country', label: 'Country', hint: 'Two letters; empty means CA' },
  { name: 'notes', label: 'Notes', type: 'textarea' },
  { name: 'active', label: 'Active', type: 'checkbox' },
]
const columns: ColumnDef<DcRoutingRead, unknown>[] = [
  colDcRoutingRead.text('partner_code', 'Partner'),
  colDcRoutingRead.text('ship_to_gln', 'Location code (GLN)'),
  colDcRoutingRead.text('dc_number', 'DC'),
  colDcRoutingRead.text('name', 'Name'),
  colDcRoutingRead.text('address1', 'Address'),
  colDcRoutingRead.text('city', 'City'),
  colDcRoutingRead.text('province', 'Province'),
  colDcRoutingRead.text('zip', 'Postal code'),
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Mark of="column" tone={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Inactive'}</Mark> },
]

/** Configuration → Partner locations (was DC routing, FR-OB-03; user 2026-12-10): a partner's place by the code its 850
 *  sends: the DC it routes to, its address, or both. */
export default function DcRoutingPage() {
  return (
    <CrudPage<DcRoutingRead, DcRoutingCreate, DcRoutingUpdate>
      title="Partner locations" singular="Partner location"
      client={dcRoutingClient} columns={columns}
      writePermission="sales.config" createSchema={createSchema} updateSchema={updateSchema} fields={fields}
      immutableOnEdit={['partner_code', 'ship_to_gln']}
      emptyValues={{ partner_code: '', ship_to_gln: '', dc_number: '', name: '', address1: '', address2: '', city: '', province: '', zip: '', country: '', notes: '', active: true }}
      toFormValues={(r) => ({ partner_code: r.partner_code, ship_to_gln: r.ship_to_gln, dc_number: r.dc_number, name: r.name, address1: r.address1,
        address2: r.address2, city: r.city, province: r.province, zip: r.zip, country: r.country, notes: r.notes, active: r.active })}
      csvImport
      errorMessages={{ 'dc_routing.taken': 'This partner already has a location for this code.' }}
      recordTitle={(r) => r.name ?? `GLN ${r.ship_to_gln}`}
      recordSubtitle={(r) => [r.partner_code, r.name && `code ${r.ship_to_gln}`, r.dc_number && `DC ${r.dc_number}`].filter(Boolean).join(' · ')}
    />
  )
}
