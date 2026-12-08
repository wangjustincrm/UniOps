// The catalog module's client definitions: only what differs from the generated defaults.
import { defineForm, defineList } from '@platform/web'

import { catalogCategory, catalogCategoryApi } from './gen/catalog.category.gen'

export const categoryPath = (id: string | number) => `/catalog/categories/${encodeURIComponent(String(id))}`

export const categoryList = defineList(catalogCategory, catalogCategoryApi.getList, {
  columns: ['code', 'name', 'active', 'updatedAt'],
  rowHref: (row) => categoryPath(row.id),
})

export const categoryForm = defineForm(catalogCategory, catalogCategoryApi, { fields: ['code', 'name'] })
