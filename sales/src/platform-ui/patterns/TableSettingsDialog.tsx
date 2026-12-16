import { useMemo } from 'react'
import { Callout } from '../primitives/Callout'
import { formatDateTime } from '../primitives/format'
import type { TableSettingsRead } from '../resource/tableSettingsApi'
import { ActionButton } from './ActionButton'
import { FormDialog } from './FormDialog'
import { SchemaForm } from './SchemaForm'
import { docOf, fieldsOf, schemaOf, valuesOf } from './tableSettingsForm'
import { useLookup } from './useRecord'
import type { TableSettingsTarget } from './views'

// The list's table settings, for everyone who opens it (the table settings design §4.6): which rows are "in
// progress" (the list then reads itself again until they are not), how often, and when it stops if nothing changes.
// Opened from the foot of the Views popover ("This table"), only for whom /meta allows it. A form, never raw JSON.

const ERRORS = {
  'entity.stale': 'Someone else changed these settings meanwhile: close and open them again.',
  'table_settings.unknown_field': 'The list has no such field any more.',
}
const key = (resource: string) => ['platform-table-settings', resource]


export function TableSettingsDialog({ target, open, onOpenChange }: { target: TableSettingsTarget; open: boolean; onOpenChange: (open: boolean) => void }) {
  const q = useLookup<TableSettingsRead>(open ? key(target.resource) : null, () => target.client.get(target.resource), { errors: 'inline' })
  const s = q.data
  const invalidates = [['platform-meta', target.basePath], key(target.resource)]
  const close = () => onOpenChange(false)
  const fields = useMemo(() => fieldsOf(s?.candidates ?? []), [s])
  const schema = useMemo(() => schemaOf(s?.candidates ?? []), [s])
  // A stale saved document is not what the list uses: the form starts from what it does use.
  const start = useMemo(() => (s ? valuesOf(s.stale || !s.saved ? s.effective : s.saved.doc, s.candidates) : {}), [s])
  return (
    <FormDialog open={open} onOpenChange={onOpenChange} title="Table settings"
      description="For everyone who opens this list. Others see a change when they next open or reload the page.">
      {q.isError && <Callout tone="danger">Could not read the table settings. Close and try again.</Callout>}
      {!s && !q.isError && <p className="text-sm text-neutral-500">Loading…</p>}
      {s && (
        <div className="flex flex-col gap-4">
          <p className="text-sm text-neutral-600">
            {s.saved ? `Saved by ${s.saved.updated_by_name ?? 'someone'}${s.saved.updated_at ? ` on ${formatDateTime(s.saved.updated_at)}` : ''}.` : 'The default settings of this list.'}
          </p>
          {s.stale && (
            <Callout tone="warning" title="The saved settings no longer fit this list">
              {s.stale_reason ?? 'They name something the list no longer has.'} The default applies until they are saved again or reset.
            </Callout>
          )}
          {s.saved && (
            <div>
              <ActionButton size="sm" variant="secondary" errorMessages={ERRORS} invalidates={invalidates} after={close}
                done="Table settings back to the default. Others see it when they reload the page."
                onAction={() => target.client.reset(target.resource, s.saved?.version)}>Reset to default</ActionButton>
            </div>
          )}
          <SchemaForm key={`${s.saved?.version ?? 0}`} schema={schema} fields={fields} defaultValues={start} errorMessages={ERRORS}
            onCancel={close} invalidates={invalidates} after={close}
            done="Table settings saved. Others see them when they reload the page."
            onSubmit={(v) => target.client.save(target.resource, docOf(v, s.candidates), s.saved?.version)} />
        </div>
      )}
    </FormDialog>
  )
}
