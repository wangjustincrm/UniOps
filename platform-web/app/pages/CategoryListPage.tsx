import { Button, Dialog, ListView, RecordForm, useCan, useT, type ListPlacement } from '@platform/web'
import { useState } from 'react'
import { useNavigate } from 'react-router'

import { categoryForm, categoryPath } from '../catalog'
import { catalogCategory } from '../gen/catalog.category.gen'
import type { CategoryDto } from '../gen/types.gen'

/** The placement comes from composition.ts, so what other modules add never touches this page. */
export function CategoryListPage({ placement }: { placement: ListPlacement<CategoryDto> }) {
  const t = useT()
  const navigate = useNavigate()
  const canCreate = useCan(catalogCategory.operations.create?.permission)
  const [open, setOpen] = useState(false)
  return (
    <>
      <h1>{t(catalogCategory.labelPlural)}</h1>
      <ListView placement={placement} label={t(catalogCategory.labelPlural)} toolbar={canCreate ? (
        <Button onPress={() => setOpen(true)}>{t('catalog.category.new')}</Button>
      ) : null} />
      <Dialog title={t('catalog.category.new')} isOpen={open} onOpenChange={setOpen}>
        {/* the dialog placement: the same form as the record page, only placement settings differ */}
        <RecordForm form={categoryForm} mode="create" autoFocus onCancel={() => setOpen(false)}
          onSaved={(saved) => { setOpen(false); navigate(categoryPath(saved.id), { state: { saved: true } }) }} />
      </Dialog>
    </>
  )
}
