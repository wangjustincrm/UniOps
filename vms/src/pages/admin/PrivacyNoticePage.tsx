/** Privacy notice (VMS phase 1, slice D) — `system_admin` only.
 *
 * Plain text shown under the public registration form and on the visitor's
 * own page (/my-visit), as text (never HTML). Every save adds one to the
 * version; each visitor row records the version the form showed.
 */
import { useState } from 'react'
import { CheckCircle2 } from 'lucide-react'
import { Button, Card, FormField, Textarea } from '@uniops/shell'
import { formatDateTime } from '@/lib/utils'
import { usePrivacyNotice, useSetPrivacyNotice } from '@/services/api'

const MAX = 4000

export default function PrivacyNoticePage() {
  const { data, isLoading, error } = usePrivacyNotice()
  const save = useSetPrivacyNotice()
  // null: not edited yet, show the saved text.
  const [draft, setDraft] = useState<string | null>(null)
  const text = draft ?? data?.text ?? ''
  const dirty = draft !== null && draft !== data?.text

  return (
    <div className="max-w-3xl">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-fg">Privacy Notice</h2>
          <p className="mt-0.5 text-xs text-fg-muted">
            Shown under the public visitor registration form and on each visitor’s own QR code page,
            as plain text. Every save makes a new version; each visitor row keeps the version that
            was shown when it was entered.
          </p>
        </div>
        <Button size="sm" icon={<CheckCircle2 className="h-4 w-4" />}
          disabled={!dirty || !text.trim() || save.isPending} loading={save.isPending}
          onClick={() => save.mutate(text, { onSuccess: () => setDraft(null) })}>
          Save
        </Button>
      </div>

      {(error ?? save.error) && (
        <p role="alert" className="mt-2 rounded-md bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          {(error ?? save.error)?.message}
        </p>
      )}
      {save.isSuccess && !dirty && (
        <p className="mt-2 rounded-md bg-success-soft px-3 py-2 text-xs text-success-fg">Saved.</p>
      )}

      <Card inset className="mt-4 p-4">
        <FormField label="Notice" hint={`${text.length} / ${MAX} characters. Plain text; line breaks are kept.`}>
          <Textarea value={text} maxLength={MAX} rows={10} disabled={isLoading}
            onChange={(e) => setDraft(e.target.value)} className="w-full resize-y" />
        </FormField>
        <p className="mt-2 text-xs text-fg-muted">
          {data
            ? data.is_default
              ? 'Version 0: the standard notice (never edited).'
              : `Version ${data.version}${data.updated_at ? `, saved ${formatDateTime(data.updated_at)}` : ''}.`
            : null}
        </p>
      </Card>
    </div>
  )
}
