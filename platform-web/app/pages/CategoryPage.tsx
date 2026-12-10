import { ListView, Notice, RecordForm, recordKeys, useT } from '@platform/web'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useLocation, useParams } from 'react-router'

import { categoryForm, categoryPanelPlacement } from '../catalog'
import { catalogCategory, catalogCategoryApi } from '../gen/catalog.category.gen'

export function CategoryPage() {
  const t = useT()
  const { id = '' } = useParams()
  const location = useLocation()
  const [saved, setSaved] = useState<boolean>(Boolean((location.state as { saved?: boolean } | null)?.saved))
  const record = useQuery({
    queryKey: recordKeys.get(catalogCategory.key, id),
    queryFn: ({ signal }) => catalogCategoryApi.get(id, { signal }),
  })
  if (record.isPending) return <p>{t('app.loading')}</p>
  if (record.isError) return <Notice tone="error">{t('error.record.not_found')}</Notice>
  const r = record.data
  const canEdit = r._allowed?.update === true
  return (
    <>
      <h1>{r.name}</h1>
      {saved ? <Notice tone="success">{t('platform.form.saved')}</Notice> : null}
      {canEdit ? (
        // the page placement: version is the one read here; the key forces a fresh form per saved version
        <RecordForm key={`${r.id}:${r.version}`} form={categoryForm} mode="update" record={r}
          onSaved={() => setSaved(true)} />
      ) : (
        <dl className="details">
          <dt>{t('catalog.category.code')}</dt><dd>{r.code}</dd>
          <dt>{t('catalog.category.name')}</dt><dd>{r.name}</dd>
          <dt>{t('catalog.category.active')}</dt><dd>{r.active ? t('platform.yes') : t('platform.no')}</dd>
        </dl>
      )}
      <aside className="panel">
        <h2>{t('catalog.category.active_panel')}</h2>
        <ListView placement={categoryPanelPlacement} fixed={{ active: true }} label={t('catalog.category.active_panel')} />
      </aside>
    </>
  )
}
