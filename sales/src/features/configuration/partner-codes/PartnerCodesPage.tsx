import { z } from 'zod'
import { CrudPage, type ColumnDef, type FieldSpec , columnsOf } from '@/platform-ui'
import { itemOptions, partnerOptions } from '../lookups'
import {
  partnerCodesClient,
  type PartnerCodeCreate, type PartnerCodeRead, type PartnerCodeUpdate,
} from './partnerCodesApi'

const colPartnerCodeRead = columnsOf<PartnerCodeRead>()

const required = z.string().trim().min(1, 'Required').max(100)
// Empty: none (the order line says its unit); else one of the item's units (the server checks it).
const unit = z.string().trim().max(20).nullish().transform((v) => (v ? v : null))
const createSchema = z.object({ partner_code: required, buyer_part: required, item_code: required, unit })
const updateSchema = z.object({ item_code: required, unit })
const fields: FieldSpec[] = [
  { name: 'partner_code', label: 'Partner', required: true, type: 'reference', loadOptions: partnerOptions },
  { name: 'buyer_part', label: 'Buyer part', required: true, hint: "This partner's own number for the item; it never matches another partner's lines." },
  { name: 'item_code', label: 'Item', required: true, type: 'reference', loadOptions: itemOptions },
  { name: 'unit', label: 'Unit', hint: "The unit this code is sold in, one of the item's units (e.g. CASE for a case-of-6 listing: "
    + '1 ordered = 6 EA). Empty: the order line says its unit.' },
]
const columns: ColumnDef<PartnerCodeRead, unknown>[] = [
  colPartnerCodeRead.text('partner_code', 'Partner'),
  colPartnerCodeRead.text('buyer_part', 'Buyer part'),
  colPartnerCodeRead.text('item_code', 'Item'),
  colPartnerCodeRead.text('unit', 'Unit'),
]

/** Configuration → Partner codes (FR-OB-02): buyer part numbers per partner. */
export default function PartnerCodesPage() {
  return (
    <CrudPage<PartnerCodeRead, PartnerCodeCreate, PartnerCodeUpdate>
      title="Partner codes" singular="partner code"
      
      client={partnerCodesClient} columns={columns}
      writePermission="sales.config" createSchema={createSchema} updateSchema={updateSchema} fields={fields}
      immutableOnEdit={['partner_code', 'buyer_part']}
      emptyValues={{ partner_code: '', buyer_part: '', item_code: '', unit: '' }}
      toFormValues={(r) => ({ partner_code: r.partner_code, buyer_part: r.buyer_part, item_code: r.item_code, unit: r.unit ?? '' })}
      csvImport
      errorMessages={{ 'partner_code.taken': 'This partner already uses this buyer part.',
        'partner_code.unit_unknown': "The item has no such unit: use one of its units (Items → the item's Units)." }}
      recordTitle={(r) => `${r.partner_code} ${r.buyer_part}`}
      recordSubtitle={(r) => `→ ${r.item_code}${r.unit ? ` (${r.unit})` : ''}`}
    />
  )
}
