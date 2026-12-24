import { Text, columnsOf, type ColumnDef } from '@/platform-ui'
import type { CustomerRead } from './customersApi'

const col = columnsOf<CustomerRead>()

/** A customer's columns (the Customers list). */
export const customerColumns: ColumnDef<CustomerRead, unknown>[] = [
  { accessorKey: 'name', header: 'Name', cell: ({ row }) => <Text weight="medium">{row.original.name ?? '—'}</Text> },
  col.text('email', 'Email'),
  col.text('phone', 'Phone'),
  col.number('order_count', 'Orders'),
  col.money('net_spent', 'Net spent', { currency: 'currency' }),
  col.datetime('last_order_at', 'Last order'),
  col.datetime('first_order_at', 'First order'),
  col.path('last_place', 'Last place'),
  col.text('shopify_customer_id', 'Shopify customer ID'),
]
