// The catalog module's client definitions: only what differs from the generated defaults.
import { defineForm, defineList, definePlacement } from '@platform/web'

import { catalogCategory, catalogCategoryApi } from './gen/catalog.category.gen'

export const categoryPath = (id: string | number) => `/catalog/categories/${encodeURIComponent(String(id))}`

export const categoryList = defineList(catalogCategory, catalogCategoryApi.getList, {
  columns: ['code', 'name', 'active', 'updatedAt'],
  rowHref: (row) => categoryPath(row.id),
})

// One definition, three places. Columns, search, sort and fetching come from `categoryList`.
/** The main page: every category, a row opens the record. */
export const categoryPagePlacement = definePlacement(categoryList, { id: 'catalog.category.list.page' })
/** A panel beside a record: the active categories, fewer columns. */
export const categoryPanelPlacement = definePlacement(categoryList, {
  id: 'catalog.category.list.panel', columns: ['code', 'name'], pageSize: 25, fixedParams: { active: { op: '=' } },
})
/** A picker: the active categories, a row is chosen instead of opened. */
export const categoryPickerPlacement = definePlacement(categoryList, {
  id: 'catalog.category.list.picker', row: 'select', columns: ['code', 'name'], pageSize: 25, fixedParams: { active: { op: '=' } },
})

export const categoryForm = defineForm(catalogCategory, catalogCategoryApi, { fields: ['code', 'name'] })
