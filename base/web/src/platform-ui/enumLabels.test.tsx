import { fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { CrudPage } from './patterns/CrudPage'
import { filterText } from './patterns/listView'
import { PermissionProvider } from './patterns/PermissionGate'
import { QueryTable } from './patterns/QueryTable'
import { fieldsOf } from './patterns/tableSettingsForm'
import { ViewsProvider } from './patterns/ViewsProvider'
import type { FieldMeta, ListMeta } from './resource/listMeta'
import type { QuerySpec } from './resource/querySpec'
import type { ResourceClient } from './resource/ResourceClient'
import type { ViewsClient } from './resource/viewsApi'
import { z } from 'zod'

// An enum whose list declares its values' labels (Repository.enums as a mapping: a workflow's states) reads in words
// wherever it is chosen or shown; the wire keeps the values. One without labels reads as before.

const STATUS: FieldMeta = { name: 'status', label: 'Status', type: 'enum', enum_values: ['lead', 'active'],
  enum_labels: { lead: 'Lead', active: 'In use' }, filterable: true, sortable: true, groupable: true, operators: ['in', 'not_in'], in_row: true }
const meta: ListMeta = { version: 1, searchable: true, default_sort: [], fields: [STATUS], views: [] }

const table = (spec: QuerySpec) => render(<QueryClientProvider client={new QueryClient()}>
  <QueryTable<{ id: number; status: string }> columns={[]} rows={[{ id: 1, status: 'active' }]} total={1} spec={spec} rowKey={(r) => r.id}
    resource={{ basePath: '/enum-labels', meta: async () => meta }} onSpecChange={() => {}} searchable
    groups={spec.group ? [{ key: ['active'], count: 7 }] : undefined} />
</QueryClientProvider>)

describe('an enum with labels', () => {
  it('a filter chip says the label; without labels, the value', () => {
    expect(filterText({ field: 'status', op: 'in', value: ['lead', 'active'] }, STATUS)).toBe('Status is Lead or In use')
    expect(filterText({ field: 'status', op: 'in', value: ['lead', 'gone'] }, STATUS)).toBe('Status is Lead or gone')
    expect(filterText({ field: 'status', op: 'in', value: ['lead'] }, { ...STATUS, enum_labels: undefined })).toBe('Status is lead')
  })

  it('a group is headed by the label', async () => {
    table({ page: 1, pageSize: 50, group: [{ field: 'status' }] })
    const head = await screen.findByRole('button', { name: /Status:.*In use/ })
    expect(head).toHaveTextContent('7')
  })

  it('the search panel offers the labels', async () => {
    table({ page: 1, pageSize: 50 })
    fireEvent.click(await screen.findByRole('button', { name: /^Search on any field/ }))
    const panel = await screen.findByRole('dialog', { name: 'Search on any field' })
    fireEvent.click(within(panel).getByRole('button', { name: 'Add Status' }))
    fireEvent.keyDown(within(panel).getByRole('combobox', { name: 'Status: value' }), { key: 'ArrowDown' })
    expect(await screen.findByRole('option', { name: 'Lead' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'In use' })).toBeInTheDocument()
  })

  it('the table settings offer the labels, and keep the values', () => {
    const fields = fieldsOf([{ name: 'status', label: 'Status', type: 'enum', ops: ['in'], enum_values: ['lead', 'active'], enum_labels: STATUS.enum_labels }])
    expect(fields.find((f) => f.type === 'multiselect')!.options).toEqual([{ value: 'lead', label: 'Lead' }, { value: 'active', label: 'In use' }])
  })
})

describe('CrudPage inactiveLabel', () => {
  type Rec = { id: number; name: string; active: boolean }
  const views = { list: async () => [] } as unknown as ViewsClient
  it.each([[undefined, 'Inactive'], ['Disabled', 'Disabled']])('the badge of a record that is off: %s → %s', async (inactiveLabel, said) => {
    const client = { basePath: `/off-${said}`, list: async () => ({ items: [{ id: 1, name: 'A', active: false }], total: 1 }),
      meta: async () => ({ ...meta, fields: [] }) } as unknown as ResourceClient<Rec, Rec, Rec>
    render(<QueryClientProvider client={new QueryClient()}><ViewsProvider client={views}><PermissionProvider can={() => true}>
      <CrudPage<Rec, Rec, Rec> title="Things" client={client} columns={[{ accessorKey: 'name', header: 'Name' }]} writePermission="w"
        createSchema={z.object({ name: z.string() })} updateSchema={z.object({ name: z.string() })} fields={[{ name: 'name', label: 'Name' }]}
        emptyValues={{ name: '' }} toFormValues={(r) => ({ ...r })} inactiveLabel={inactiveLabel} />
    </PermissionProvider></ViewsProvider></QueryClientProvider>)
    fireEvent.click(await screen.findByText('A'))
    expect(await within(await screen.findByRole('dialog')).findByText(said)).toBeInTheDocument()
  })
})
