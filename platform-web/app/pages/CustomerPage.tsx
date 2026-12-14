import { Notice, RecordDetails, RecordHistory, useRecord, useT } from '@platform/web'
import { useParams } from 'react-router'

import { salesCustomer, salesCustomerApi } from '../gen/sales.customer.gen'

/** A customer as the Customers page opens them: who they are (email and phone hidden until revealed) and what their
 *  orders say of them. Read only: customers are made by their orders. */
export function CustomerPage() {
  const t = useT()
  const { id = '' } = useParams()
  const record = useRecord(salesCustomer, salesCustomerApi, id)
  if (record.isPending) return <p>{t('app.loading')}</p>
  if (record.isError) return <Notice tone="error">{t('error.record.not_found')}</Notice>
  const r = record.data
  return (
    <>
      <h1>{r.name ?? t('sales.customer.unnamed')}</h1>
      <RecordDetails resource={salesCustomer} record={r} api={salesCustomerApi}
        fields={['name', 'email', 'phone', 'shopifyCustomerId']} />
      <h2>{t('sales.customer.orders')}</h2>
      <RecordDetails resource={salesCustomer} record={r}
        fields={['orderCount', 'netSpent', 'currency', 'mixedCurrency', 'firstOrderAt', 'lastOrderAt', 'lastPlace']} />
      <RecordHistory resource={salesCustomer} api={salesCustomerApi} record={r} />
    </>
  )
}
