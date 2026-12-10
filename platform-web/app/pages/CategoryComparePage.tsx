import { RefPicker, recordKeys, useT, type RefValue } from '@platform/web'
import { useQuery } from '@tanstack/react-query'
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
  const t = useT()
  const [value, setValue] = useState<RefValue | null>(null)
  const id = value?.id ?? ''
  const record = useQuery({
    queryKey: recordKeys.get(catalogCategory.key, id),
    queryFn: ({ signal }) => catalogCategoryApi.get(id, { signal }),
    enabled: value !== null,
  })
  return (
    <section aria-label={label}>
      <RefPicker placement={categoryPickerPlacement} fixed={{ active: true }} label={label} value={value} onChange={setValue} />
      {record.data ? (
        <dl className="details">
          <dt>{t('catalog.category.code')}</dt><dd>{record.data.code}</dd>
          <dt>{t('catalog.category.name')}</dt><dd>{record.data.name}</dd>
          <dt>{t('catalog.category.version')}</dt><dd>{record.data.version}</dd>
        </dl>
      ) : null}
    </section>
  )
}
