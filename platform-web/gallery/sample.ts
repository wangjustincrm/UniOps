// An in-memory server for the gallery: the generated category definition, with a list that searches, filters, sorts
// and pages like the backend and a form API that answers with the backend's own problems.
import { ApiProblem, defineForm, defineList, definePlacement, defineRelation, type ListFetch } from '@platform/web'

import { catalogCategory } from '../app/gen/catalog.category.gen'
import { notesCategoryNote } from '../app/gen/notes.category_note.gen'
import { requestsRequest } from '../app/gen/requests.request.gen'
import type { ActionIn, CategoryDto, ChangeSetOut, CustomerDto, PagedResultDto_ChangeSetOut_, CategoryNoteDto, CreateCategoryIn, CreateCategoryNoteIn, LifecycleIn, RequestDto, RequestLineDto, UpdateCategoryIn, UpdateCategoryNoteIn, UpdateRequestIn } from '../app/gen/types.gen'

const NAMES = ['Beverages', 'Cleaning supplies', 'Cold storage', 'Electrical parts', 'Filters', 'Forklift service', 'Furniture',
  'Gloves and masks', 'Hand tools', 'Labels', 'Laboratory', 'Lubricants', 'Office paper', 'Packaging film', 'Pallets',
  'Pipe fittings', 'Printing', 'Pumps', 'Safety shoes', 'Sensors', 'Software', 'Spare belts', 'Steel', 'Training',
  'Transport', 'Uniforms', 'Valves', 'Waste removal', 'Water treatment', 'Workshop rental']
const day = (n: number) => new Date(Date.UTC(2026, 10, 1 + n, 14, 30)).toISOString()
const rows: CategoryDto[] = NAMES.map((name, i) => ({
  id: `sample-${i + 1}`, code: `CAT-${String(i + 1).padStart(3, '0')}`, name, active: i % 9 !== 4, version: 1,
  createdAt: day(i), updatedAt: i % 3 === 0 ? null : day(i + 2), _allowed: { update: true },
}))
export const sampleRecord = rows[0]

const pause = (ms: number) => new Promise((r) => setTimeout(r, ms))

const fetchSample: ListFetch<CategoryDto> = async (query = {}) => {
  await pause(250)
  const q = query.q?.toLowerCase() ?? ''
  let out = rows.filter((r) => `${r.code} ${r.name}`.toLowerCase().includes(q))
  for (const rule of query.filter ?? []) {
    const [field, , ...value] = rule.split(':')
    out = out.filter((r) => r[field as keyof CategoryDto] === JSON.parse(value.join(':')))
  }
  const desc = query.sort?.startsWith('-') ?? false
  const key = (query.sort ?? 'code').replace(/^-/, '') as keyof CategoryDto
  out = [...out].sort((a, b) => String(a[key] ?? '').localeCompare(String(b[key] ?? '')) * (desc ? -1 : 1))
  const size = query.size ?? 25
  const at = ((query.page ?? 1) - 1) * size
  return { items: out.slice(at, at + size), totalCount: out.length }
}

const COLUMNS = ['code', 'name', 'active', 'updatedAt']
const rowHref = (r: CategoryDto) => `/sample/${r.id}`
const list = (fetch: ListFetch<CategoryDto>) => defineList(catalogCategory, fetch, { columns: COLUMNS, rowHref, pageSize: 25 })

export const sampleList = list(fetchSample)
const active = { active: { op: '=' } } as const
export const pagePlacement = definePlacement(sampleList, { id: 'gallery.page' })
export const filteredPlacement = definePlacement(defineList(catalogCategory, fetchSample, { columns: COLUMNS, rowHref, pageSize: 25, filters: ['active'] }), { id: 'gallery.filtered' })
// the sample has no session, so its "new" button asks for no permission
const openCategory = { ...catalogCategory, labelPlural: 'gallery.all_categories', operations: { ...catalogCategory.operations, create: { ...catalogCategory.operations.create!, permission: null } } }
export const openPagePlacement = definePlacement(defineList(openCategory, fetchSample, { columns: ['code', 'name', 'active'], rowHref, pageSize: 25 }), { id: 'gallery.whole' })
export const panelPlacement = definePlacement(sampleList, { id: 'gallery.panel', columns: ['code', 'name'], fixedParams: active })
export const pickerPlacement = definePlacement(sampleList, {
  id: 'gallery.picker', row: 'select', columns: ['code', 'name'], fixedParams: active })
export const loadingPlacement = definePlacement(list(() => new Promise(() => {})), { id: 'gallery.loading', columns: ['code', 'name'] })
export const emptyPlacement = definePlacement(list(async () => ({ items: [], totalCount: 0 })), { id: 'gallery.empty', columns: ['code', 'name'] })
export const failedPlacement = definePlacement(list(async () => { throw new Error('sample failure') }), { id: 'gallery.failed', columns: ['code', 'name'] })

function refuse(code: string | undefined, self?: string): void {
  if (code && rows.some((r) => r.code === code && r.id !== self)) {
    throw new ApiProblem(409, 'catalog.category.code_taken', 'Code taken',
      [{ loc: ['code'], code: 'catalog.category.code_taken', params: {} }], 'sample')
  }
}
export const sampleForm = defineForm(catalogCategory, {
  create: async (body: CreateCategoryIn): Promise<CategoryDto> => {
    await pause(500)
    refuse(body.code)
    return { ...sampleRecord, ...body, id: `sample-new-${body.code}`, version: 1 }
  },
  update: async (id: string, body: UpdateCategoryIn): Promise<CategoryDto> => {
    await pause(500)
    refuse(body.code ?? undefined, id)
    return { ...sampleRecord, code: body.code ?? sampleRecord.code, name: body.name ?? sampleRecord.name, id, version: body.version + 1 }
  },
}, { fields: ['code', 'name'] })

// A second module's sample records: notes, kept apart from the categories they belong to.
let notes: CategoryNoteDto[] = [['sample-1', 'Cold drinks only'], ['sample-3', 'Check the temperature log'], ['sample-6', 'Yearly contract']]
  .map(([categoryId, text], i) => ({ id: `note-${i}`, categoryId, text, version: 1, createdAt: day(i) }))
export const sampleNotes = defineRelation(notesCategoryNote, async (query = {}) => {
  await pause(600)
  const ids = JSON.parse(query.filter![0].slice('categoryId:in:'.length)) as string[]
  const items = notes.filter((n) => ids.includes(n.categoryId))
  return { items, totalCount: items.length }
}, { by: 'categoryId' })
export const sampleNoteForm = defineForm(notesCategoryNote, {
  create: async (body: CreateCategoryNoteIn): Promise<CategoryNoteDto> => {
    await pause(300)
    const note = { id: `note-${body.categoryId}`, categoryId: body.categoryId, text: body.text, version: 1, createdAt: day(9) }
    notes = [...notes, note]
    return note
  },
  update: async (id: string, body: UpdateCategoryNoteIn): Promise<CategoryNoteDto> => {
    await pause(300)
    notes = notes.map((n) => (n.id === id ? { ...n, text: body.text, version: n.version + 1 } : n))
    return notes.find((n) => n.id === id)!
  },
}, { fields: ['text'] })

// Sample requests with the backend's rules: a draft is submitted, a submitted one is decided by somebody else.
const line = (request: string, lineNo: number, description: string, quantity: string, unit: string): RequestLineDto =>
  ({ id: `${request}-line-${lineNo}`, requestId: request, lineNo, description, quantity, unit })
const request = (id: string, over: Partial<RequestDto>): RequestDto => ({ id, title: 'Two pallets of filters', categoryId: 'sample-5',
  lines: [line(id, 1, 'Filter cartridge 10 in', '48', 'each'), line(id, 2, 'Filter housing', '2.5', 'box')],
  details: 'For the trial in January', status: 'submitted', version: 2, createdAt: day(20), createdByName: 'Sam Carter', submittedAt: day(21),
  _refs: { categoryId: { id: 'sample-5', label: 'Filters', masked: false } }, _allowed: {}, ...over })
const requests: Record<string, RequestDto> = {
  draft: request('draft', { status: 'draft', version: 1, submittedAt: null, createdByName: 'You', _allowed: { update: true, submit: true } }),
  waiting: request('waiting', { _allowed: { approve: true, reject: true } }),
  mine: request('mine', { createdByName: 'You', _allowed: { approve: false, reject: false }, _refusals: { approve: 'sod.same_actor', reject: 'sod.same_actor' } }),
}
// The sample history the server would give for each request: newest first; a line's change is its own entry.
const created = (id: string, who: string): ChangeSetOut[] => [
  { id: `${id}-h1`, op: 'create', action: 'requests.request.create', actorName: who, createdAt: day(20),
    changes: [{ field: 'title', new: 'Two pallets of filters' }, { field: 'status', new: 'draft' }, { field: 'details', new: 'For the trial' }] },
  { id: `${id}-h2`, op: 'create', action: 'requests.request.create', actorName: who, createdAt: day(20),
    part: { resource: 'requests.request_line', id: `${id}-line-1`, lineNo: 1 },
    changes: [{ field: 'description', new: 'Filter cartridge 10 in' }, { field: 'quantity', new: '40' }, { field: 'unit', new: 'each' }] },
]
const histories: Record<string, ChangeSetOut[]> = {
  draft: created('draft', 'You'),
  waiting: [
    { id: 'waiting-h4', op: 'update', action: 'requests.request.submit', actorName: 'Sam Carter', createdAt: day(21),
      changes: [{ field: 'status', old: 'draft', new: 'submitted' }, { field: 'submittedAt', new: day(21) }] },
    { id: 'waiting-h3', op: 'update', action: 'requests.request.update', actorName: 'Sam Carter', createdAt: day(20),
      part: { resource: 'requests.request_line', id: 'waiting-line-1', lineNo: 1 }, changes: [{ field: 'quantity', old: '40', new: '48' }] },
    { id: 'waiting-h0', op: 'update', action: 'requests.request.update', actorName: 'Sam Carter', createdAt: day(20),
      changes: [{ field: 'details', old: 'For the trial', new: 'For the trial in January' }] },
    ...created('waiting', 'Sam Carter'),
  ],
  mine: created('mine', 'You'),
}
const step = (change: (note: string | undefined) => Partial<RequestDto>) => async (id: string, body: ActionIn | LifecycleIn) => {
  await pause(400)
  requests[id] = { ...requests[id], ...change(body._reason), version: requests[id].version + 1 }
  return { outcomes: [], record: requests[id], job: null }
}
const decided = (status: 'approved' | 'rejected') => step((note) => ({ status, decidedByName: 'You', decisionNote: note ?? null, _allowed: {} }))
export const requestApi = {
  get: async (id: string) => requests[id],
  history: async (id: string): Promise<PagedResultDto_ChangeSetOut_> => ({ items: histories[id] ?? [], totalCount: null, nextAfter: null }),
  update: async (id: string, { version: _, _reason: __, _acks: ___, categoryId, title, lines, ...body }: UpdateRequestIn) => {
    await pause(400)
    // the sample applies a lines patch the way the server does: remove, change, then add at the end
    let kept = (requests[id].lines ?? []).filter((l) => !lines?.remove?.includes(l.id))
      .map((l) => ({ ...l, ...lines?.update?.find((u) => u.id === l.id) }) as RequestLineDto)
    for (const { _key: key, ...added } of lines?.add ?? []) {
      kept = [...kept, { ...added, id: `${id}-line-${key}`, requestId: id, lineNo: Math.max(0, ...kept.map((l) => l.lineNo)) + 1 } as RequestLineDto]
    }
    const name = rows.find((r) => r.id === categoryId)?.name
    requests[id] = { ...requests[id], ...body, lines: kept, ...(title ? { title } : {}), version: requests[id].version + 1,
      ...(categoryId && name ? { categoryId, _refs: { categoryId: { id: categoryId, label: name, masked: false } } } : {}) }
    return requests[id]
  },
  actionSubmit: step(() => ({ status: 'submitted', submittedAt: day(22), _allowed: {}, _refusals: { approve: 'sod.same_actor' } })),
  actionApprove: decided('approved'),
  actionReject: decided('rejected'),
  actionReturnForEdit: step((note) => ({ status: 'draft', submittedAt: null, returnedByName: 'You', returnNote: note ?? null,
    returnedAt: day(23), _allowed: {} })),
}
export const sampleRequestForm = defineForm(requestsRequest, requestApi, { fields: ['title', 'categoryId', 'details'], lines: { fields: ['description', 'quantity', 'unit'] },
  pickers: { categoryId: { placement: pickerPlacement, fixed: { active: true } } } })

/** A customer whose email and phone the server withheld. */
export const sampleCustomer: CustomerDto = { id: 'cust-1', version: 3, name: 'Ada Example', email: null, phone: null, shopifyCustomerId: '7001',
  orderCount: 4, netSpent: '312.5', currency: 'CAD', mixedCurrency: false, firstOrderAt: '2026-03-02T15:00:00Z', lastOrderAt: '2026-11-20T18:30:00Z',
  lastPlace: 'Toronto', createdAt: '2026-03-02T15:00:00Z', _masked: ['email', 'phone'] }
