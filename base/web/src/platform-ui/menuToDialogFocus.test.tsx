import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { PermissionProvider } from './index'
import { RecordActionBar } from './patterns/RecordActionBar'
import { ConfirmAction } from './patterns/ConfirmAction'
import { Dialog } from './primitives/Dialog'

// "⋯" → an item that opens a dialog (Cancel order…, every record action with a form): the focus goes into the dialog,
// and back to "⋯" when it closes — the item is gone with its menu (a11y, the user's review 2026-12-01).
function Record() {
  const [confirming, setConfirming] = useState(false)
  return (
    <Dialog open onOpenChange={() => {}} title="SMP-1030">
      <RecordActionBar items={[
        { id: 'ship', label: 'Ship', primary: 1, onSelect: () => {} },
        { id: 'cancel', label: 'Cancel order…', tone: 'destructive', opensDialog: true, refreshes: false, onSelect: () => setConfirming(true) },
      ]} />
      <ConfirmAction open={confirming} onOpenChange={setConfirming} title="Cancel order SMP-1030?" destructive confirmLabel="Cancel order"
        onConfirm={() => {}} />
    </Dialog>
  )
}

function renderRecord() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><PermissionProvider can={() => true}><Record /></PermissionProvider></QueryClientProvider>)
}

describe('"⋯" → a dialog', () => {
  it('the focus goes into the dialog, and back to "⋯" when it closes', async () => {
    renderRecord()
    const more = screen.getByRole('button', { name: 'More actions' })
    act(() => more.focus())
    fireEvent.keyDown(more, { key: 'Enter' })
    const item = await screen.findByRole('menuitem', { name: /Cancel order/ })
    act(() => item.focus())
    fireEvent.keyDown(item, { key: 'Enter' })
    const confirm = await screen.findByRole('alertdialog', { name: 'Cancel order SMP-1030?' })
    await waitFor(() => expect(confirm.contains(document.activeElement)).toBe(true))
    fireEvent.click(within(confirm).getByRole('button', { name: /^Cancel$|Keep|Back/ }))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(more))
  })
})
