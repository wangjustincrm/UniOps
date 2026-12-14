// Module `sales` on the client: today's Customers list on the core, read only. One list definition serves the
// Customers page (state in the URL, filter bar) and the customer picker an order form will use.
import { defineList, definePlacement } from '@platform/web'

import { salesCustomer, salesCustomerApi } from './gen/sales.customer.gen'

export const customerPath = (id: string | number) => `/sales/customers/${encodeURIComponent(String(id))}`

export const customerList = defineList(salesCustomer, salesCustomerApi.getList, {
  columns: ['name', 'email', 'orderCount', 'netSpent', 'currency', 'lastOrderAt', 'lastPlace'],
  rowHref: (row) => customerPath(row.id),
  filters: ['orderCount', 'netSpent', 'lastOrderAt', 'currency', 'mixedCurrency'],
})
export const customerPagePlacement = definePlacement(customerList, { id: 'sales.customer.list.page', state: 'url' })
/** For the order form (not built yet): choose a customer by name; no filter bar. */
export const customerPickerPlacement = definePlacement(customerList, {
  id: 'sales.customer.list.picker', row: 'select', columns: ['name', 'lastPlace', 'orderCount'], filters: [], pageSize: 25,
})
