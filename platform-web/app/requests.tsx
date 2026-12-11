// Module `requests` on the client: only what differs from the generated defaults. The category picker is catalog's and is
// handed in by composition.ts; this file does not import another module.
import { defineForm, defineList, definePlacement, type FormPicker } from '@platform/web'

import { requestsRequest, requestsRequestApi } from './gen/requests.request.gen'

export const requestPath = (id: string | number) => `/requests/${encodeURIComponent(String(id))}`

export const requestList = defineList(requestsRequest, requestsRequestApi.getList, {
  columns: ['title', 'categoryId', 'status', 'createdByName', 'createdAt'], rowHref: (row) => requestPath(row.id),
})
export const requestPagePlacement = definePlacement(requestList, { id: 'requests.request.list.page' })

export const defineRequestForm = (category: FormPicker) =>
  defineForm(requestsRequest, requestsRequestApi, {
    fields: ['title', 'categoryId', 'details'], pickers: { categoryId: category },
    lines: { fields: ['description', 'quantity', 'unit'] },
  })
