import { Mark, type ColumnDef, type CrudPageProps, columnsOf } from '@/platform-ui'
import { itemsClient, kindLabel, unitsText, type ItemCreate, type ItemRead, type ItemUpdate } from './itemsApi'
import { itemCreateSchema, itemEmptyValues, itemFields, itemToFormValues, itemUpdateSchema } from './itemSchema'

const colItemRead = columnsOf<ItemRead>()

const columns: ColumnDef<ItemRead, unknown>[] = [
  colItemRead.text('item_code', 'Item'),
  colItemRead.text('description', 'Description'),
  { accessorKey: 'kind', header: 'Kind', cell: ({ row }) => kindLabel(row.original.kind) },
  colItemRead.text('brand', 'Brand'),
  colItemRead.text('sku', 'SKU'),
  colItemRead.text('gtin', 'GTIN'),
  { id: 'units', header: 'Units', cell: ({ row }) => unitsText(row.original.units) },
  { accessorKey: 'active', header: 'Status', meta: { card: 'badge' },
    cell: ({ row }) => <Mark of="column" tone={row.original.active ? 'success' : 'neutral'}>{row.original.active ? 'Active' : 'Inactive'}</Mark> },
]

const errorMessages: Record<string, string> = {
  'item.code_taken': 'An item with this code already exists.',
  'item.ea_required': 'Every item needs the unit EA with factor 1.',
  'entity.stale': 'Someone else changed this item. Close the form and open it again.',
}

/** The Item Master (FR-OB-02) as one declaration: its list (Configuration → Items) and its record — in the list's
 *  sheet and in its own tab (/items/:code) the same view. */
export const itemCrud: CrudPageProps<ItemRead, ItemCreate, ItemUpdate> = {
  title: 'Items', singular: 'item',
  
  client: itemsClient, columns,
  writePermission: 'sales.config', createSchema: itemCreateSchema, updateSchema: itemUpdateSchema,
  fields: itemFields, immutableOnEdit: ['item_code'], emptyValues: itemEmptyValues, toFormValues: itemToFormValues,
  csvImport: true, errorMessages,
  recordTitle: (i) => i.item_code,
  recordSubtitle: (i) => [i.description, i.units.map((u) => `${u.unit} ${Number(u.factor_ea)} EA`).join(' · ')].filter(Boolean).join(' — '),
  recordKey: (i) => ({ type: 'sales.item', key: i.item_code }),
}
