import { TreePage, useCan } from '@/platform-ui'
import { CUSTOMER_KINDS, customerGroupsTree } from './trees'

/** Who the customers are (user 2026-12-01): channel → account → banner → province → city → location → store. */
export default function CustomerGroupsPage() {
  const canWrite = useCan('sales.config')
  return <TreePage title="Customer groups" client={customerGroupsTree} kinds={CUSTOMER_KINDS} canWrite={canWrite} autoCreatedNote="Made by the orders' filing — to review"
    hint="Orders are filed here by themselves: a retailer's DC by its GLN, wherever it is put; an order without a DC under its account. Move DCs under a banner by hand." />
}
