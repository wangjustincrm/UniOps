import { createResourceClient } from '@/platform-ui'
import { api } from '@/lib/api'

// Mirrors sales-api app/schemas/customers.py (hand-written, see partnersApi.ts). Personal data: every read needs
// sales.customer.read (the server's), so only its holders reach this page.
export interface CustomerRead {
  id: number
  name: string | null
  email: string
  phone: string | null
  shopify_customer_id: string | null
  first_order_at: string | null
  last_order_at: string | null
  order_count: number
  /** Their orders' net (total less refunds), the total while Shopify has sent none. */
  net_spent: string | null
  currency: string | null
  /** Their counted orders are in more than one currency: no Net spent (never added across currencies). */
  mixed_currency: boolean
  /** Where their latest order with a place went: a path of names. */
  last_place: string | null
  version: number
  created_at: string
  updated_at: string | null
}

export interface CustomerAddress { address: Record<string, unknown>; orders: number; last_used: string }

export interface CustomerDetail extends CustomerRead {
  /** The addresses their orders went to (read from the orders, the latest first; at most 20). */
  addresses: CustomerAddress[]
}

export const CUSTOMER_READ = 'sales.customer.read'
export const customersClient = createResourceClient<CustomerRead, never>(api, '/customers')
export const fetchCustomer = (id: number) => api.get<CustomerDetail>(`/customers/${id}`)
