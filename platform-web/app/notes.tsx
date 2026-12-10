// Module `notes` on the client: what it adds to the category list. `catalog` does not import this file; composition.ts
// joins them.
import { defineForm, defineListExtension, defineRelation, Notice, RecordForm, useRelated, useT, type RowActionProps } from '@platform/web'

import { catalogCategory } from './gen/catalog.category.gen'
import { notesCategoryNote, notesCategoryNoteApi } from './gen/notes.category_note.gen'
import type { CategoryDto } from './gen/types.gen'

const noteOfCategory = defineRelation(notesCategoryNote, notesCategoryNoteApi.getList, { by: 'categoryId' })
const noteForm = defineForm(notesCategoryNote, notesCategoryNoteApi, { fields: ['text'] })

function EditNote({ row, close }: RowActionProps<CategoryDto>) {
  const t = useT()
  const note = useRelated(noteOfCategory, row.id)
  if (note.isPending) return <p>{t('app.loading')}</p>
  if (note.isError) return <Notice tone="error">{t('platform.list.unavailable')}</Notice>
  const place = note.data ? { mode: 'update' as const, record: note.data } : { mode: 'create' as const, fixed: { categoryId: row.id } }
  return <RecordForm form={noteForm} {...place} autoFocus onSaved={close} onCancel={close} />
}

export const categoryNotes = defineListExtension(catalogCategory, {
  module: 'notes',
  columns: (list) => list.addAfter('name', {
    name: 'notes.text', label: 'notes.category_note.text', permission: notesCategoryNote.permissions.read,
    related: noteOfCategory, show: 'text' }),
  actions: [{ name: 'notes.edit', label: 'notes.category_note.edit', permission: notesCategoryNote.permissions.write, content: EditNote }],
})
