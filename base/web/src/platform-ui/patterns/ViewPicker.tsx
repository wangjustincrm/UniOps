import { useState } from 'react'
import { Check, ChevronDown, CopyPlus, MoreHorizontal, RotateCcw, Save, Settings2, Star } from 'lucide-react'
import { Dialog } from '../primitives/Dialog'
import { DropdownMenu } from '../primitives/DropdownMenu'
import { IconButton } from '../primitives/IconButton'
import { Popover } from '../primitives/Popover'
import { ToolbarPopover } from './ToolbarPopover'
import { Button, Input } from '../primitives/shell'
import { cn } from '../lib/cn'
import { errorText } from '../resource/businessError'
import { ConfirmAction } from './ConfirmAction'
import { useNotices } from './notices'
import { TableSettingsDialog } from './TableSettingsDialog'
import type { CurrentView, ViewPickerModel } from './views'

const ERRORS = { 'view.name_taken': 'You already have a view with that name.' }

/** The view picker right after a list's Search and filters (design §13.19; the user, 2026-11-27): system views and
 *  my views; a dot when the list differs from the chosen view (ViewActions then offers
 *  Save / Save as new / Reset); per view of mine: Rename, Set as default, Delete. At its foot, "This table": the
 *  list's Table settings (for everyone), where this person may change them. */
export function ViewPicker({ model }: { model: ViewPickerModel }) {
  // What a view action did, in the list's status row (a name the server refuses stays at its field).
  const notices = useNotices()
  const said = <A extends unknown[]>(fn: (...a: A) => Promise<void>, text: (...a: A) => string) => async (...a: A) => {
    try {
      await fn(...a)
      notices.notify({ key: 'view', tone: 'success', text: text(...a) })
    } catch (e) {
      notices.notify({ key: 'view', tone: 'error', text: `The view was not saved: ${errorText(e, ERRORS)}` })
      throw e
    }
  }
  const [open, setOpen] = useState(false)
  const [naming, setNaming] = useState<{ title: string; initial: string; done: (name: string) => Promise<void> } | null>(null)
  const [deleting, setDeleting] = useState<{ id: number; name: string } | null>(null)
  const [settings, setSettings] = useState(false)
  const { current, dirty } = model
  const isCurrent = (v: CurrentView) => current?.kind === v.kind &&
    (v.kind === 'system' ? current.kind === 'system' && current.key === v.key : current.kind === 'mine' && current.id === v.id)
  const choose = (v: CurrentView) => { model.select(v); setOpen(false) }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Popover
        open={open}
        onOpenChange={setOpen}
        className="w-72 p-1"
        trigger={
          <button type="button" aria-label={`View: ${current?.name ?? 'none'}${dirty ? ' (unsaved changes)' : ''}`}
            title={dirty ? 'Unsaved changes to this view: Save or Save as new keeps them; a reload drops them' : undefined}
            className="inline-flex h-10 max-w-[16rem] items-center gap-2 rounded-lg border border-neutral-200 bg-white px-3 text-sm font-medium text-neutral-800 hover:bg-neutral-50">
            <span className="truncate">{current?.name ?? 'Views'}</span>
            {/* the dot says what it means in words too (UX 20): a phone has no tooltip */}
            {dirty && <span aria-hidden className="h-2 w-2 shrink-0 rounded-full bg-warning-500" />}
            {dirty && <span aria-hidden className="shrink-0 text-xs font-normal text-warning-700" data-unsaved>unsaved</span>}
            <ChevronDown className="h-4 w-4 shrink-0 text-neutral-500" />
          </button>
        }
      >
        <Section title="System views">
          {model.system.map((s) => {
            const v: CurrentView = { kind: 'system', key: s.key, name: s.name }
            return <Row key={s.key} label={s.name} current={isCurrent(v)} onChoose={() => choose(v)} />
          })}
        </Section>
        <Section title="My views">
          {model.mine.length === 0 && <p className="px-2 py-1.5 text-xs text-neutral-500">None yet: change the list, then Save as new.</p>}
          {model.mine.map((m) => {
            const v: CurrentView = { kind: 'mine', id: m.id, name: m.name }
            return (
              <Row key={m.id} label={m.name} current={isCurrent(v)} isDefault={m.is_default} onChoose={() => choose(v)}
                actions={
                  <DropdownMenu
                    label={`${m.name} view`}
                    align="end"
                    items={[
                      { label: 'Rename', opensDialog: true,
                        onSelect: () => { setOpen(false); setNaming({ title: 'Rename the view', initial: m.name, done: said((n: string) => model.rename(m.id, n), (n) => `View renamed to "${n}"`) }) } },
                      { label: m.is_default ? 'Remove as default' : 'Set as default', onSelect: () => { void said(() => model.setDefault(m.id, !m.is_default),
                        () => (m.is_default ? `"${m.name}" no longer opens the list` : `"${m.name}" now opens the list`))().catch(() => {}) } },
                      { label: 'Delete', opensDialog: true, separated: true, onSelect: () => { setOpen(false); setDeleting({ id: m.id, name: m.name }) } },
                    ]}
                    trigger={
                      <button type="button" aria-label={`${m.name}: more`} className="rounded p-1 text-neutral-500 hover:bg-neutral-200 hover:text-neutral-700">
                        <MoreHorizontal className="h-3.5 w-3.5" />
                      </button>
                    }
                  />
                }
              />
            )
          })}
        </Section>
        {model.tableSettings && (
          <Section title="This table">
            <li>
              <button type="button" data-help="list.tableSettings" onClick={() => { setOpen(false); setSettings(true) }}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-neutral-50">
                <Settings2 aria-hidden className="h-3.5 w-3.5 shrink-0 text-neutral-500" />
                <span className="truncate">Table settings…</span>
              </button>
            </li>
          </Section>
        )}
      </Popover>
      {model.tableSettings && <TableSettingsDialog target={model.tableSettings} open={settings} onOpenChange={setSettings} />}
      {naming && <NameDialog {...naming} onClose={() => setNaming(null)} />}
      <ConfirmAction
        open={deleting !== null}
        onOpenChange={(o) => { if (!o) setDeleting(null) }}
        title={`Delete the view "${deleting?.name ?? ''}"?`}
        description="Only the view is deleted; nothing in the list changes."
        confirmLabel="Delete"
        destructive
        onConfirm={async () => { if (deleting) await said(() => model.remove(deleting.id), () => `View "${deleting.name}" deleted`)() }}
      />
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div role="group" aria-label={title} className="py-1">
      <p className="px-2 pb-1 text-xs font-medium uppercase tracking-wide text-neutral-500">{title}</p>
      <ul className="flex flex-col">{children}</ul>
    </div>
  )
}

function Row({ label, current, isDefault, onChoose, actions }: {
  label: string; current: boolean; isDefault?: boolean; onChoose: () => void; actions?: React.ReactNode
}) {
  return (
    <li className={cn('flex items-center gap-1 rounded', current && 'bg-neutral-100')}>
      <button type="button" aria-current={current || undefined} onClick={onChoose}
        className="flex min-w-0 flex-1 items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-neutral-50">
        <Check className={cn('h-3.5 w-3.5 shrink-0', current ? 'opacity-100' : 'opacity-0')} />
        <span className="truncate">{label}</span>
        {isDefault && <Star aria-label="default" className="h-3 w-3 shrink-0 fill-current text-warning-500" />}
      </button>
      {actions}
    </li>
  )
}

function NameDialog({ title, initial, done, onClose }: {
  title: string; initial: string; done: (name: string) => Promise<void>; onClose: () => void
}) {
  const [name, setName] = useState(initial)
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState(false)
  const submit = async () => {
    if (!name.trim() || pending) return
    setPending(true)
    setError(null)
    try {
      await done(name.trim())
      onClose()
    } catch (e) {
      setError(e)
    } finally {
      setPending(false)
    }
  }
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose() }} title={title}
      footer={<>
        <Button variant="secondary" onClick={onClose} disabled={pending}>Cancel</Button>
        <Button onClick={() => void submit()} disabled={pending || !name.trim()}>Save</Button>
      </>}>
      <form data-enter-submits onSubmit={(e) => { e.preventDefault(); void submit() }} className="flex flex-col gap-2">
        <Input aria-label="View name" value={name} autoFocus maxLength={80} onChange={(e) => setName(e.target.value)} />
        {error != null && <p role="alert" className="text-sm text-danger-700">{errorText(error, ERRORS)}</p>}
      </form>
    </Dialog>
  )
}

// Toolbar icons share one size with the other toolbar controls.
/** What the list's changes can become: Save (my view), Save as new, Reset. Shown only when there are changes. */
export function ViewActions({ model }: { model: ViewPickerModel }) {
  const notices = useNotices()
  const said = <A extends unknown[]>(fn: (...a: A) => Promise<void>, text: (...a: A) => string) => async (...a: A) => {
    try {
      await fn(...a)
      notices.notify({ key: 'view', tone: 'success', text: text(...a) })
    } catch (e) {
      notices.notify({ key: 'view', tone: 'error', text: `The view was not saved: ${errorText(e, ERRORS)}` })
      throw e
    }
  }
  const { current, dirty } = model
  if (!dirty) return model.stale ? <span role="status" className="text-xs text-warning-700">Saved by an older version: review it, then Save.</span> : null
  return (
    <span className="inline-flex items-center gap-1">
      {current?.kind === 'mine' && (
        <IconButton label="Save view" icon={<Save className="h-4 w-4" />} disabled={model.busy} className={TOOL}
          onClick={() => { void said(() => model.save(), () => `View "${current.name}" saved`)().catch(() => {}) }} />
      )}
      <SaveAsNew busy={model.busy} save={said(model.saveAs, (n) => `Saved as the view "${n}"`)} />
      <IconButton label="Reset to the saved view" icon={<RotateCcw className="h-4 w-4" />} disabled={model.busy} className={TOOL}
        onClick={model.reset} />
    </span>
  )
}

const TOOL = 'h-8 w-8 rounded-lg border border-neutral-200 bg-white'

/** Save as new: an icon opening a small popover with the name. */
function SaveAsNew({ busy, save }: { busy: boolean; save: (name: string) => Promise<void> }) {
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [pending, setPending] = useState(false)
  const submit = async () => {
    if (!name.trim() || pending) return
    setPending(true)
    setError(null)
    try {
      await save(name.trim())
      setOpen(false)
      setName('')
    } catch (e) {
      setError(e)
    } finally {
      setPending(false)
    }
  }
  return (
    <ToolbarPopover label="Save as a new view" icon={<CopyPlus className="h-4 w-4" />} title="Save as a new view" open={open}
      onOpenChange={(o) => { setOpen(o); if (!o) setError(null) }} disabled={busy} width="w-72"
      actions={<>
        <Button size="sm" variant="secondary" onClick={() => setOpen(false)} disabled={pending}>Cancel</Button>
        <Button size="sm" onClick={() => void submit()} disabled={pending || !name.trim()}>Save</Button>
      </>}>
      <form data-enter-submits onSubmit={(e) => { e.preventDefault(); void submit() }}>
        <Input aria-label="View name" placeholder="Name of the view" value={name} autoFocus maxLength={80} onChange={(e) => setName(e.target.value)} />
      </form>
      {error != null && <p role="alert" className="text-sm text-danger-700">{errorText(error, ERRORS)}</p>}
    </ToolbarPopover>
  )
}
