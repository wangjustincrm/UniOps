import { ListPage } from '@/platform-ui'
import { customerColumns } from './customerColumns'
import { CustomerRecord } from './CustomerRecord'
import { customersClient, type CustomerRead } from './customersApi'

/** Orders → Customers (user 2026-12-01): the online buyers, with what their orders say of them — how many, net spent,
 *  where they last ordered to. A row opens the customer's record. Personal data: sales.customer.read (the menu offers
 *  the page only to its holders; the server refuses everyone else). */
export default function CustomersPage() {
  return (
    <ListPage<CustomerRead> resource={customersClient} title="Customers" columns={customerColumns}
      emptyTitle="No customer yet" emptyText="A customer is made from their first Shopify order with an email."
      detailSize="xl" renderDetail={(r) => <CustomerRecord row={r} />} />
  )
}
