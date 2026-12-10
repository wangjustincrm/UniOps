// An in-memory server for the gallery: the generated category definition, with a list that searches, filters, sorts
// and pages like the backend and a form API that answers with the backend's own problems.
import { ApiProblem, defineForm, defineList, definePlacement, defineRelation, type ListFetch } from '@platform/web'

import { catalogCategory } from '../app/gen/catalog.category.gen'
import { notesCategoryNote } from '../app/gen/notes.category_note.gen'
import type { CategoryDto, CategoryNoteDto, CreateCategoryIn, CreateCategoryNoteIn, UpdateCategoryIn, UpdateCategoryNoteIn } from '../app/gen/types.gen'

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
