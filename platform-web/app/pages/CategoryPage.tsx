import { ListView, Notice, RecordDetails, RecordForm, RecordHistory, useRecord, useT } from '@platform/web'
import { useState } from 'react'
import { useLocation, useParams } from 'react-router'

import { categoryForm, categoryPanelPlacement } from '../catalog'
import { catalogCategory, catalogCategoryApi } from '../gen/catalog.category.gen'

export function CategoryPage() {
  const t = useT()
  const { id = '' } = useParams()
  const location = useLocation()
  const [saved, setSaved] = useState<boolean>(Boolean((location.state as { saved?: boolean } | null)?.saved))
  const record = useRecord(catalogCategory, catalogCategoryApi, id)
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
        <RecordDetails resource={catalogCategory} record={r} fields={['code', 'name', 'active']} />
      )}
      <RecordHistory resource={catalogCategory} api={catalogCategoryApi} record={r} />
      <aside className="panel">
        <h2>{t('catalog.category.active_panel')}</h2>
        <ListView placement={categoryPanelPlacement} fixed={{ active: true }} label={t('catalog.category.active_panel')} />
      </aside>
    </>
  )
}
