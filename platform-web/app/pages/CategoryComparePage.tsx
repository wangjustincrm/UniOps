import { RecordDetails, RefPicker, useRecord, useT, type RefValue } from '@platform/web'
import { useState } from 'react'

import { categoryPickerPlacement } from '../catalog'
import { catalogCategory, catalogCategoryApi } from '../gen/catalog.category.gen'

/** Two references to the same resource on one page: one picker placement, two independent instances. */
export function CategoryComparePage() {
  const t = useT()
  return (
    <>
      <h1>{t('catalog.category.compare')}</h1>
      <Side label={t('catalog.category.compare_first')} />
      <Side label={t('catalog.category.compare_second')} />
    </>
  )
}

function Side({ label }: { label: string }) {
  const [value, setValue] = useState<RefValue | null>(null)
  const record = useRecord(catalogCategory, catalogCategoryApi, value?.id ?? null)
  return (
    <section aria-label={label}>
      <RefPicker placement={categoryPickerPlacement} fixed={{ active: true }} label={label} value={value} onChange={setValue} />
      {record.data ? <RecordDetails resource={catalogCategory} record={record.data} fields={['code', 'name', 'version']} /> : null}
    </section>
  )
}
