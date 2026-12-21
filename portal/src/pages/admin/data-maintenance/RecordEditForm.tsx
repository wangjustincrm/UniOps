import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { EntitySchema, FieldSpec, RefHit } from '@/services/adminApi'
import { adminApi } from '@/services/adminApi'
import { ReferencePicker } from './ReferencePicker'
import { ReferenceListPicker, type RefListItem } from './ReferenceListPicker'
import { LineItemsEditor, type LineRow } from './LineItemsEditor'
import { ApprovalStatePanel } from './ApprovalStatePanel'
import { useConfirmDialog } from '@uniops/shell'
import { codeLabel, fieldLabel, humanizeCode } from '@/lib/labels'
import { cn, formatDate, formatDateTime } from '@/lib/utils'

import { Checkbox, Input, Select, Button, Modal as ShellModal } from '@uniops/shell'
interface Props { schema: EntitySchema; record: Record<string, unknown>; onClose: () => void }

/** An enum option as words ("in_review" → "In Review"); the option value stays the stored code. */
function optionLabel(schema: EntitySchema, field: string, code: string): string {
  return codeLabel(field, code, `${schema.system}:${schema.key}`)
    ?? (/^[a-z][a-z0-9_]*$/.test(code) ? humanizeCode(code) : code)
}

/** A read-only value as the lists show it; dates are not the stored ISO text. */
function readOnlyText(f: FieldSpec, value: string): string {
  if (!value) return ''
  if (f.type === 'datetime') return formatDateTime(value)
  if (f.type === 'date') return formatDate(value)
  return value
}

/** Line numbers without the database's padding zeros: a quantity "10.0000" → "10",
 *  a price "12.5000" → "12.50". Same number; a real 4th decimal is kept. */
function tidyLine(schema: EntitySchema, row: LineRow): LineRow {
  const price = schema.child?.price_field ?? 'unit_price'
  const out: LineRow = { ...row }
  for (const f of schema.child?.fields ?? []) {
    const v = row[f.name]
    if (f.type !== 'decimal' || v == null || !/^-?\d+\.\d+$/.test(String(v))) continue
    const [whole, frac] = String(v).split('.')
    let kept = frac.replace(/0+$/, '')
    if (f.name === price) kept = kept.padEnd(2, '0')
    out[f.name] = kept ? `${whole}.${kept}` : whole
  }
  return out
}

export function RecordEditForm({ schema, record, onClose }: Props) {
  const id = String(record.id)
  const qc = useQueryClient()
  const { data: full } = useQuery({
    queryKey: ['admin-record', schema.system, schema.key, id],
    queryFn: () => adminApi.get(schema.system, schema.key, id),
  })
  const [form, setForm] = useState<Record<string, string>>({})
  const [refLabels, setRefLabels] = useState<Record<string, string>>({})
  const [refDirty, setRefDirty] = useState<Record<string, string>>({})   // name → new id
  // reference_list fields (invoice_ids / gr_ids): held as {id,label} so the
  // list stays readable, and sent back as a bare id array on save.
  const [refLists, setRefLists] = useState<Record<string, RefListItem[]>>({})
  const [refListDirty, setRefListDirty] = useState<Record<string, boolean>>({})
  const [lines, setLines] = useState<LineRow[]>([])
  const [linesDirty, setLinesDirty] = useState(false)
  const [regenPo, setRegenPo] = useState(true)
  const [vendorChanged, setVendorChanged] = useState(false)
  const [acceptLineTotal, setAcceptLineTotal] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  // In-page confirm / notices where this form used the browser's pop-ups.
  const dlg = useConfirmDialog()

  useEffect(() => {
    if (!full) return
    setForm(Object.fromEntries(schema.fields.map((f) => [f.name, full[f.name] == null ? '' : String(full[f.name])])))
    // A user reference has no name column; the server resolves its label
    // (service._ref_labels) so the person is named, not their uuid (UI-USER-001,
    // ISS-0183). Systems that don't send it keep the raw value.
    const refNames = (full._ref_labels ?? {}) as Record<string, string>
    setRefLabels(Object.fromEntries(schema.fields.filter((f) => f.type === 'reference')
      .map((f) => [f.name, f.ref_name_field ? String(full[f.ref_name_field] ?? '') : (refNames[f.name] ?? String(full[f.name] ?? ''))])))
    setLines(((full.line_items as LineRow[] | undefined) ?? []).map((r) => tidyLine(schema, r)))
    setLinesDirty(false)
    setAcceptLineTotal(false)
    // Labels are resolved server-side (service._ref_list_labels) — an id that
    // resolves to nothing still comes back, labelled, so a Save never silently
    // drops a link other services are still reading.
    const labels = (full._ref_list_labels ?? {}) as Record<string, RefListItem[]>
    setRefLists(Object.fromEntries(schema.fields.filter((f) => f.type === 'reference_list')
      .map((f) => [f.name, labels[f.name] ?? []])))
    setRefListDirty({})
  }, [full, schema])

  const isRef = (f: FieldSpec) => f.type === 'reference'
  const pickRef = (f: FieldSpec, hit: RefHit) => {
    setRefDirty((p) => ({ ...p, [f.name]: hit.id }))
    setRefLabels((p) => ({ ...p, [f.name]: hit.label }))
    if (f.name === 'vendor_id') setVendorChanged(true)
  }

  // A PA's subtotal is not editable here: the lines are its only input, so an
  // edited line set that no longer adds up to it changes what the PA pays. The
  // backend refuses that unless confirmed (admin/service.py edit_record); say
  // it up front with both numbers rather than after a failed save.
  const cents = (v: unknown) => Math.round((Number(v) || 0) * 100)
  const linesCents = lines.reduce((s, r) => s + cents((Number(r.qty) || 0) * (Number(r.unit_price) || 0)), 0)
  const subtotalShift = schema.key === 'pa' && linesDirty && full != null
    && linesCents !== cents(full.subtotal)
    ? { from: (cents(full.subtotal) / 100).toFixed(2), to: (linesCents / 100).toFixed(2) }
    : null

  const save = async () => {
    setError('')
    if (schema.key === 'po' && vendorChanged && regenPo &&
        !(await dlg.confirm({
          title: 'Regenerate PO number',
          message: 'Regenerate the PO number for the new vendor? This rewrites the number across PR/PA/GR/invoice/tasks/approval records.',
          confirmLabel: 'Regenerate',
          tone: 'primary',
        })))
      return
    const editable = schema.fields.filter((f) => f.editable)
    const patch: Record<string, unknown> = {}
    for (const f of editable) {
      if (isRef(f)) { if (refDirty[f.name] !== undefined) patch[f.name] = refDirty[f.name] }
      else if (f.type === 'reference_list') {
        // Only send it when actually touched: an untouched field would round-trip
        // a paid PA's links through validation for no reason.
        if (refListDirty[f.name]) patch[f.name] = (refLists[f.name] ?? []).map((v) => v.id)
      }
      else if (f.type === 'bool') patch[f.name] = form[f.name] === 'true'
      else patch[f.name] = form[f.name] === '' ? null : form[f.name]
    }
    // Same rule as the reference_list fields above: send it only when the
    // operator actually touched it. The array is not inert — the backend
    // recomputes the header from whatever arrives (admin/service.py
    // _apply_line_items), so sending an untouched one makes every save a
    // recompute. On a record with no line items that recompute reads an
    // empty array and zeroes the header: 91 of production's 6,478 PAs carry
    // no lines (the agreement route never creates any), and editing a title
    // on one of those would wipe its subtotal and payment amount.
    if (schema.child && linesDirty) patch.line_items = lines
    setSaving(true)
    try {
      const res = await adminApi.editWithOptions(schema.system, schema.key, id, patch,
        { regeneratePoNumber: schema.key === 'po' && vendorChanged && regenPo,
          acceptLineTotal: subtotalShift != null && acceptLineTotal })
      // Changing an agreement's owner also moves its open confirm-period tasks
      // (epms-api admin/service.py). Say so: the whole point of that repair is
      // that the new owner can now act, and this dialog otherwise closes with
      // no sign anything beyond the field itself changed.
      const moved = Number(res?.confirm_tasks_reassigned ?? 0)
      if (moved > 0) {
        await dlg.notify({
          title: 'Owner updated',
          message: `Owner updated. ${moved} open service-confirmation task(s) moved to the new owner.`,
        })
      }
      // An invoice edit is re-sent to Finance's AP record (epms-api admin.py
      // _resync_invoice_ap). Surface a failed re-send, and a bill already in NC
      // that now carries stale values, or the admin never learns either.
      const apNotes: string[] = []
      const apSync = res?.ap_sync
      if (typeof apSync === 'string' && apSync !== 'ok') apNotes.push(apSync)
      const apNc = res?.ap_nc_warning
      if (typeof apNc === 'string') apNotes.push(apNc)
      if (apNotes.length) await dlg.notify({ title: 'Saved', message: `Saved.\n\n${apNotes.join('\n\n')}` })
      // editWithOptions bypasses useAdminEdit's mutation, so mirror its invalidation
      // key here (see useAdminEdit in hooks/useAdmin.ts) plus the full-record query.
      await qc.invalidateQueries({ queryKey: ['admin', schema.system, schema.key] })
      await qc.invalidateQueries({ queryKey: ['admin-record', schema.system, schema.key, id] })
      onClose()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Save failed')
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
    {/* Closes only by Cancel / the close button (no Escape, no backdrop), as before. */}
    <ShellModal open onClose={onClose} closeOnEscape={false} size="full" className={schema.child ? 'max-w-[78rem]' : 'max-w-3xl'}
      title={`Edit ${schema.label} · ${String(record[schema.number_field] ?? '')}`}
      footer={<>
        <Button variant="subtle" size="xs" onClick={onClose} className="text-sm">Cancel</Button>
        <Button size="sm" onClick={save} disabled={saving || (subtotalShift != null && !acceptLineTotal)}>
          {saving ? 'Saving…' : 'Save'}
        </Button>
      </>}>

        <section className={cn('mb-5 grid grid-cols-2 gap-3', schema.child && 'lg:grid-cols-3')}>
          {schema.fields.map((f) => (
            <div key={f.name}
              className={`flex flex-col gap-1${f.type === 'reference_list' ? ' col-span-2' : ''}`}>
              <label className="text-xs font-medium text-fg-secondary">{fieldLabel(f)}{!f.editable && ' (read-only)'}</label>
              {isRef(f) && f.editable ? (
                <ReferencePicker system={schema.system} source={f.ref_source ?? ''}
                  valueLabel={refLabels[f.name] ?? ''} onPick={(h) => pickRef(f, h)} />
              ) : f.type === 'reference_list' ? (
                <ReferenceListPicker system={schema.system} source={f.ref_source ?? ''}
                  value={refLists[f.name] ?? []}
                  onChange={(next) => {
                    setRefLists((p) => ({ ...p, [f.name]: next }))
                    setRefListDirty((p) => ({ ...p, [f.name]: true }))
                  }} />
              ) : f.type === 'enum' && f.options ? (
                <Select selectSize="sm" value={form[f.name] ?? ''} disabled={!f.editable}
                  onChange={(e) => setForm((p) => ({ ...p, [f.name]: e.target.value }))}
                 >
                  {!f.options.includes(form[f.name]) && form[f.name] && <option value={form[f.name]}>{optionLabel(schema, f.name, form[f.name])} (current)</option>}
                  {f.options.map((o) => <option key={o} value={o}>{optionLabel(schema, f.name, o)}</option>)}
                </Select>
              ) : f.type === 'bool' ? (
                <Checkbox checked={form[f.name] === 'true'} disabled={!f.editable}
                  onChange={(e) => setForm((p) => ({ ...p, [f.name]: String(e.target.checked) }))}
                  className="self-start" />
              ) : (
                <Input inputSize="sm" value={f.editable ? (form[f.name] ?? '') : readOnlyText(f, form[f.name] ?? '')} disabled={!f.editable}
                  onChange={(e) => setForm((p) => ({ ...p, [f.name]: e.target.value }))}
                  />
              )}
            </div>
          ))}
        </section>

        {schema.key === 'po' && vendorChanged && (
          <label className="mb-4 flex items-center gap-2 text-sm">
            <Checkbox checked={regenPo} onChange={(e) => setRegenPo(e.target.checked)} />
            Regenerate PO number for the new vendor (cascades across linked records)
          </label>
        )}

        {schema.child && (
          <section className="mb-5">
            <LineItemsEditor child={schema.child} rows={lines} optionLabel={(field, code) => optionLabel(schema, field, code)}
              onChange={(rows) => { setLines(rows); setLinesDirty(true) }} />
          </section>
        )}

        {subtotalShift && (
          <div className="mb-5 rounded-lg border border-warning-line bg-warning-soft p-3 text-sm text-warning-fg">
            <p>
              These lines total <span className="font-mono font-semibold">{subtotalShift.to}</span>, but this PA's
              pre-tax amount is <span className="font-mono font-semibold">{subtotalShift.from}</span>.
              Saving will change the pre-tax amount, tax and payment amount to follow the lines.
            </p>
            <label className="mt-2 flex items-center gap-2">
              <Checkbox checked={acceptLineTotal}
                onChange={(e) => setAcceptLineTotal(e.target.checked)} />
              Change the pre-tax amount from {subtotalShift.from} to {subtotalShift.to}
            </label>
          </div>
        )}

        {/* Keep in sync with service.APPROVAL_STATE_ENTITIES on the backend. */}
        {['pr', 'po', 'pa', 'agreement'].includes(schema.key) && (
          <section className="mb-5">
            <ApprovalStatePanel system={schema.system} entity={schema.key} recordId={id}
              currentStep={full?.approval_step_idx == null ? null : Number(full.approval_step_idx)} />
          </section>
        )}

        {error && <p className="mt-1 text-xs text-danger-fg">{error}</p>}
    </ShellModal>
    {dlg.dialog}
    </>
  )
}
