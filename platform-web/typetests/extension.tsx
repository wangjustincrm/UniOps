// An extension names things inside its own module, anchors to real columns, and fits only its own record type.
import { defineListExtension, defineRelation, extendPlacement, type RowActionProps } from '@platform/web'

import { categoryPagePlacement } from '../app/catalog'
import { catalogCategory } from '../app/gen/catalog.category.gen'
import { notesCategoryNote, notesCategoryNoteApi } from '../app/gen/notes.category_note.gen'
import type { CategoryDto, CategoryNoteDto } from '../app/gen/types.gen'

const related = defineRelation(notesCategoryNote, notesCategoryNoteApi.getList, { by: 'categoryId' })
// @ts-expect-error not a field of the related record
defineRelation(notesCategoryNote, notesCategoryNoteApi.getList, { by: 'category' })

const column = { label: 'x', permission: null, related, show: 'text' }
const onCategory = (_: RowActionProps<CategoryDto>) => null
const onNote = (_: RowActionProps<CategoryNoteDto>) => null

extendPlacement(categoryPagePlacement, [defineListExtension(catalogCategory, { module: 'notes',
  columns: (l) => l.addAfter('name', { ...column, name: 'notes.text' }),
  actions: [{ name: 'notes.edit', label: 'x', permission: null, content: onCategory }] })])
// @ts-expect-error the name belongs to another module
defineListExtension(catalogCategory, { module: 'notes', columns: (l) => l.add({ ...column, name: 'other.text' }) })
// @ts-expect-error the category has no such column
defineListExtension(catalogCategory, { module: 'notes', columns: (l) => l.addAfter('colour', { ...column, name: 'notes.text' }) })
// @ts-expect-error the content expects another record
defineListExtension(catalogCategory, { module: 'notes', actions: [{ name: 'notes.edit', label: 'x', permission: null, content: onNote }] })
// @ts-expect-error an extension of another list
extendPlacement(categoryPagePlacement, [defineListExtension(notesCategoryNote, { module: 'notes', actions: [{ name: 'notes.x', label: 'x', permission: null, content: onNote }] })])
