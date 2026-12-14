import { RecordDetails, RecordHistory, RecordView, fieldText, useRecord, useT } from '@platform/web'
import { useParams } from 'react-router'

import { salesCustomer, salesCustomerApi } from '../gen/sales.customer.gen'

/** A customer as the Customers list opens them (in its sheet) and as their own page shows them: who they are (email and
 *  phone hidden until revealed), what their orders say of them, and the record's history. Read only: customers are
 *  made by their orders. */
export function CustomerView({ id }: { readonly id: string }) {
  const t = useT()
  const record = useRecord(salesCustomer, salesCustomerApi, id)
  const r = record.data
  const f = salesCustomer.fields
  return (
    <RecordView
      title={r ? r.name ?? t('sales.customer.unnamed') : ''}
      subtitle={r?.lastPlace ?? undefined}
      loading={record.isPending}
      error={record.isError && !r ? t('error.record.not_found') : null}
      onRefresh={() => void record.refetch()} refreshing={record.isFetching}
      facts={r ? [
        { label: t(f.orderCount.labelKey), value: fieldText(f.orderCount, r, t) || '0' },
        { label: t(f.netSpent.labelKey), value: fieldText(f.netSpent, r, t) || '–', hint: r.currency ?? undefined,
          tone: r.mixedCurrency ? 'warning' : 'neutral' },
        { label: t(f.lastOrderAt.labelKey), value: fieldText(f.lastOrderAt, r, t) || '–' },
      ] : []}
      tabs={r ? [
        { id: 'details', label: 'sales.customer.tab.details', render: () => (
          <RecordDetails resource={salesCustomer} record={r} api={salesCustomerApi}
            fields={['name', 'email', 'phone', 'shopifyCustomerId']} />
        ) },
        { id: 'orders', label: 'sales.customer.orders', render: () => (
          <RecordDetails resource={salesCustomer} record={r}
            fields={['orderCount', 'netSpent', 'currency', 'mixedCurrency', 'firstOrderAt', 'lastOrderAt', 'lastPlace']} />
        ) },
        { id: 'history', label: 'platform.history.title', render: () => (
          <RecordHistory resource={salesCustomer} api={salesCustomerApi} record={r} inTab />
        ) },
      ] : []}
    />
  )
}

/** The customer's own page (a link, a new tab): the same view. */
export function CustomerPage() {
  const { id = '' } = useParams()
  return <CustomerView id={id} />
}
