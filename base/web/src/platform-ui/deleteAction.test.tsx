import { act, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import { NoticeScope, PermissionProvider, RecordActionDialog, deleteAction, type ActionHost } from './index'
import { useActionsFor } from './patterns/recordActions'
import type { ActionOut, ActionResultRow } from './resource/ResourceClient'

// "Delete" for good (security review #7): shown only to who holds the type's delete key; its confirm step names the
// record and says, from the server's dry run, what stops it before anything goes.
type Row = { id: number; version: number; name: string }
const DELETE = deleteAction<Row>({ one: 'contact', many: 'contacts' }, 'contacts.delete')
const ALICE: Row = { id: 7, version: 3, name: 'Alice Example' }
const out = (row: Partial<ActionResultRow>, dry: boolean): ActionOut => ({
  action: 'delete', dry_run: dry, results: [{ id: 7, status: 'done', ...row } as ActionResultRow],
  counts: { done: row.status && row.status !== 'done' ? 0 : 1, skipped: row.status === 'skipped' ? 1 : 0, failed: 0 } })

function Shown() {
  return <p>{useActionsFor([DELETE], 'header').map((a) => a.label).join(',') || 'none'}</p>
}

function dialog(dryRow: Partial<ActionResultRow>) {
  const run = vi.fn(async (_id: string, body: { dry_run?: boolean }) => out(body.dry_run ? dryRow : {}, !!body.dry_run))
  const host: ActionHost<Row> = { run: run as ActionHost<Row>['run'], name: (r) => r.name }
  render(<QueryClientProvider client={new QueryClient()}><NoticeScope>
    <RecordActionDialog action={DELETE} one host={host} open target={{ rows: [ALICE] }} onOpenChange={() => {}} />
  </NoticeScope></QueryClientProvider>)
  return run
}

describe('deleteAction', () => {
  it('shows only to who holds the delete key', () => {
    const { unmount } = render(<PermissionProvider can={(k) => k === 'contacts.manage'}><Shown /></PermissionProvider>)
    expect(screen.getByText('none')).toBeTruthy()                       // deny: the write key alone
    unmount()
    render(<PermissionProvider can={(k) => k === 'contacts.delete'}><Shown /></PermissionProvider>)
    expect(screen.getByText('Delete')).toBeTruthy()                     // admit
    expect(DELETE.tone).toBe('destructive')
  })

  it('names the record and says what points at it; no Delete button then', async () => {
    const run = dialog({ status: 'skipped', code: 'entity.referenced', reason: '1 task points at this contact: it cannot be deleted' })
    expect(await screen.findByRole('dialog', { name: 'Delete: Alice Example' })).toBeTruthy()
    expect(await screen.findByText('1 task points at this contact: it cannot be deleted')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
    expect(run).toHaveBeenCalledTimes(1)                                // the dry run only
    expect(run.mock.calls[0][1]).toMatchObject({ dry_run: true, ids: { 7: 3 } })
  })

  it('says it goes for good and deletes on the confirm', async () => {
    const run = dialog({})
    expect(await screen.findByText('1 contact will be deleted for good')).toBeTruthy()
    expect(screen.getByText(/cannot be undone/)).toBeTruthy()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Delete' })) })
    expect(run).toHaveBeenCalledTimes(2)
    expect(run.mock.calls[1][1]).not.toHaveProperty('dry_run', true)
  })
})
