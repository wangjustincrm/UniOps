import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { ListPage, ViewsProvider, type ColumnDef } from './index'
import type { ListMeta } from './resource/listMeta'
import type { TableSettingsClient, TableSettingsRead } from './resource/tableSettingsApi'
import type { ViewsClient } from './resource/viewsApi'
import { docOf, fieldsOf, valuesOf } from './patterns/tableSettingsForm'

// The Table settings entry at the foot of the Views popover ("This table"): shown only where /meta allows this person
// to change them; the dialog is a form over the fields a rule may use, says who saved it and when, saves with the saved
// version, resets to the default, shows why saved settings no longer fit, and makes the list's /meta read again.

type Row = { id: number; code: string }
const columns: ColumnDef<Row, unknown>[] = [{ accessorKey: 'code', header: 'Code' }]
const DEFAULT = { schema: 1, live: { in_progress: [{ field: 'status', op: 'in' as const, value: ['Queued'] }], every_seconds: 5, stop_after_quiet_minutes: 3 } }
const READ: TableSettingsRead = {
  resource: 'things', effective: DEFAULT, default: DEFAULT, saved: null, stale: false, stale_reason: null,
  candidates: [{ name: 'status', label: 'Status', type: 'enum', ops: ['eq', 'in', 'is_null', 'not_null'], enum_values: ['Ready', 'Queued', 'Sent'] },
    { name: 'error', label: 'Error', type: 'text', ops: ['eq', 'in', 'is_null', 'not_null'], enum_values: [] }],
}
const metaWith = (allowed: boolean | null): ListMeta => ({ version: 1, searchable: true, default_sort: [], fields: [],
  views: [{ key: 'all', name: 'All', state: { version: 1 } }], table_settings: DEFAULT,
  capabilities: { export: null, suggest: false, actions: [], table_settings: allowed === null ? null : { allowed } } })

function mount(allowed: boolean | null, read: TableSettingsRead = READ) {
  const client: TableSettingsClient = { get: vi.fn(async () => read), save: vi.fn(async () => read), reset: vi.fn(async () => ({ ...read, saved: null })) }
  const views: ViewsClient = { list: async () => [], create: vi.fn(), update: vi.fn(), remove: vi.fn(), setDefault: vi.fn(), tableSettings: client }
  const meta = vi.fn(async () => metaWith(allowed))
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const invalidated = vi.spyOn(qc, 'invalidateQueries')
  render(<QueryClientProvider client={qc}><ViewsProvider client={views}>
    <ListPage<Row> resource={{ basePath: '/things', meta, list: async () => ({ items: [{ id: 1, code: 'A' }], total: 1 }) }} title="Things" columns={columns} />
  </ViewsProvider></QueryClientProvider>)
  return { client, invalidated }
}

async function openSettings() {
  await screen.findByText('A')
  fireEvent.click(await screen.findByRole('button', { name: /^View: All/ }))
  fireEvent.click(await screen.findByRole('button', { name: 'Table settings…' }))
  return screen.findByRole('dialog', { name: 'Table settings' })
}

describe('Table settings', () => {
  it('is offered in the Views popover only to whom /meta allows it', async () => {
    mount(false)
    await screen.findByText('A')
    fireEvent.click(await screen.findByRole('button', { name: /^View: All/ }))
    expect(await screen.findByRole('group', { name: 'System views' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'This table' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Table settings…' })).toBeNull()
  })

  it('with the capability: "This table" → Table settings…, a form over the rules; Save sends the document and reads /meta again', async () => {
    const { client, invalidated } = mount(true)
    const dialog = await openSettings()
    expect(await within(dialog).findByText('The default settings of this list.')).toBeInTheDocument()
    expect(within(dialog).getByText(/Others see a change when they next open or reload the page/)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Rule 1: field')).toHaveTextContent('Status')
    fireEvent.change(within(dialog).getByLabelText('Refresh every (seconds)'), { target: { value: '10' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(client.save).toHaveBeenCalledWith('things',
      { schema: 1, live: { in_progress: [{ field: 'status', op: 'in', value: ['Queued'] }], every_seconds: 10, stop_after_quiet_minutes: 3 } }, undefined))
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['platform-meta', '/things'] }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Table settings' })).toBeNull())
    expect(await screen.findByText(/Table settings saved. Others see them when they reload the page./)).toBeInTheDocument()
  })

  it('says who saved them and when; Reset to default sends the saved version', async () => {
    const saved = { doc: { ...DEFAULT, live: { ...DEFAULT.live, every_seconds: 20 } }, version: 4, updated_by_name: 'Ann Admin', updated_at: '2026-12-16T14:20:00Z' }
    const { client, invalidated } = mount(true, { ...READ, saved, effective: saved.doc })
    const dialog = await openSettings()
    expect(await within(dialog).findByText(/^Saved by Ann Admin on /)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Refresh every (seconds)')).toHaveValue(20)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Reset to default' }))
    await waitFor(() => expect(client.reset).toHaveBeenCalledWith('things', 4))
    await waitFor(() => expect(invalidated).toHaveBeenCalledWith({ queryKey: ['platform-meta', '/things'] }))
  })

  it('saved settings that no longer fit: the reason, the default in the form, and Reset', async () => {
    const saved = { doc: { schema: 1, live: { in_progress: [{ field: 'gone', op: 'eq' as const, value: 'x' }], every_seconds: 5, stop_after_quiet_minutes: 3 } },
      version: 2, updated_by_name: 'Ann Admin', updated_at: '2026-12-16T14:20:00Z' }
    mount(true, { ...READ, saved, stale: true, stale_reason: "this list has no field 'gone' its rows carry" })
    const dialog = await openSettings()
    expect(await within(dialog).findByText('The saved settings no longer fit this list')).toBeInTheDocument()
    expect(within(dialog).getByText(/this list has no field 'gone' its rows carry/)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Rule 1: field')).toHaveTextContent('Status')
    expect(within(dialog).getByRole('button', { name: 'Reset to default' })).toBeInTheDocument()
  })
})

describe('a flag in the Table settings form', () => {
  const FLAG = { name: 'active', label: 'Active', type: 'bool', ops: ['eq' as const], enum_values: ['true', 'false'] }
  const TEXT = { name: 'error', label: 'Error', type: 'text', ops: ['eq' as const], enum_values: [] }

  it('is a Yes / No select, kept as true / false text', () => {
    const field = fieldsOf([FLAG]).find((f) => f.name === 'rule0_v_active')!
    expect(field.type).toBe('select')  // one value: not a multi-select, not a text box
    expect(field.options).toEqual([{ value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }])
    const doc = { schema: 1, live: { in_progress: [{ field: 'active', op: 'eq' as const, value: 'false' }], every_seconds: 5, stop_after_quiet_minutes: 3 } }
    const v = valuesOf(doc, [FLAG])
    expect(v.rule0_v_active).toBe('false')
    expect(docOf(v, [FLAG]).live?.in_progress).toEqual([{ field: 'active', op: 'eq', value: 'false' }])  // back as it was
  })

  it('a text field keeps its free text box (no select)', () => {
    expect(fieldsOf([TEXT]).some((f) => f.name.startsWith('rule0_v_'))).toBe(false)
    expect(fieldsOf([TEXT]).find((f) => f.name === 'rule0_text')?.type).toBe('text')
  })
})
