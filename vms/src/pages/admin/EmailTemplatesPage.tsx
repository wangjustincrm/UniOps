/** Invitation email templates (VMS phase 1, slice D) — `system_admin` only.
 *
 * One template per invitation email: subject, body, "Copy to the Host" and
 * "Copy to the area supervisor" (off by default; the supervisor is set per
 * zone in VMS Admin → Zones). Placeholders are {{name}} from the list shown
 * next to each template; the server refuses unknown ones, and placeholders
 * that could hold text typed by people outside the company in a subject.
 * The older VMS emails (approval, training, reminders …) are not templated.
 *
 * Every email goes as plain text plus a simple HTML version with the logo on
 * top. The HTML preview is rendered by the server (everything escaped) and
 * shown in a sandboxed frame.
 */
import { useState } from 'react'
import { CheckCircle2, Eye, ImageOff, RotateCcw, Send, Upload } from 'lucide-react'
import {
  Badge, Button, Card, Checkbox, FileInput, FormField, Input, Textarea, useConfirmDialog,
} from '@uniops/shell'
import {
  useDeleteEmailLogo, useEmailLogo, useEmailTemplates, usePreviewEmailTemplate, useResetEmailTemplate,
  useSaveEmailTemplate, useSendEmailTemplateTest, useSetEmailLogo, type EmailTemplate,
} from '@/services/api'

const MAX_LOGO_BYTES = 200 * 1024

export default function EmailTemplatesPage() {
  const { data: templates, isLoading, error } = useEmailTemplates()
  const [selected, setSelected] = useState<string | null>(null)
  const current = templates?.find((t) => t.key === (selected ?? templates[0]?.key))

  return (
    <div className="max-w-6xl">
      <h2 className="text-base font-semibold text-fg">Email Templates</h2>
      <p className="mt-0.5 max-w-3xl text-xs text-fg-muted">
        The emails of visitor invitations. Each one is sent as plain text and as a simple HTML email
        with the logo below on top. Until a template is edited it uses the standard wording.
        The other VMS emails (approval, training, reminders, overdue, cancel) are not changed here.
      </p>

      <LogoCard />

      {(error) && (
        <p className="mt-3 rounded-md bg-danger-soft px-3 py-2 text-xs text-danger-fg">{error.message}</p>
      )}
      {isLoading && <p className="mt-4 text-xs text-fg-muted">Loading…</p>}

      {templates && current && (
        <div className="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-[16rem_1fr]">
          <Card inset className="h-fit p-1">
            <ul aria-label="Email templates">
              {templates.map((t) => (
                <li key={t.key}>
                  <Button variant={t.key === current.key ? 'secondary' : 'ghost'} size="sm"
                    className="w-full justify-between text-left" aria-current={t.key === current.key}
                    onClick={() => setSelected(t.key)}>
                    <span className="truncate">{t.label}</span>
                    {!t.is_default && <Badge variant="accent">Edited</Badge>}
                  </Button>
                </li>
              ))}
            </ul>
          </Card>
          {/* Remounts when the saved template changes, so the draft starts from it. */}
          <TemplateEditor
            key={`${current.key}|${current.subject}|${current.body}|${current.copy_host}|${current.copy_area_supervisor}`}
            template={current}
          />
        </div>
      )}
    </div>
  )
}

// ── One template ─────────────────────────────────────────────────────────────

function TemplateEditor({ template: t }: { template: EmailTemplate }) {
  const save = useSaveEmailTemplate()
  const reset = useResetEmailTemplate()
  const preview = usePreviewEmailTemplate()
  const test = useSendEmailTemplateTest()
  const dlg = useConfirmDialog()

  const [subject, setSubject] = useState(t.subject)
  const [body, setBody] = useState(t.body)
  const [copyHost, setCopyHost] = useState(t.copy_host)
  const [copySupervisor, setCopySupervisor] = useState(t.copy_area_supervisor)

  const dirty = subject !== t.subject || body !== t.body
    || copyHost !== t.copy_host || copySupervisor !== t.copy_area_supervisor
  const busy = save.isPending || reset.isPending
  const actionError = save.error ?? reset.error ?? preview.error ?? test.error
  const draft = { key: t.key, subject, body }

  return (
    <Card inset className="p-4">
      {dlg.dialog}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-fg">{t.label}</p>
          <p className="mt-0.5 text-xs text-fg-muted">To: {t.recipients}</p>
          {t.notes && <p className="mt-0.5 text-xs text-fg-muted">{t.notes}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" icon={<RotateCcw className="h-4 w-4" />}
            disabled={busy || (t.is_default && !dirty)}
            onClick={() => dlg.ask({
              title: 'Reset to default',
              message: `Put “${t.label}” back to the standard wording and copy settings?`,
              confirmLabel: 'Reset',
              onConfirm: () => reset.mutate(t.key),
            })}>
            Reset to default
          </Button>
          <Button size="sm" icon={<CheckCircle2 className="h-4 w-4" />}
            disabled={!dirty || busy || !subject.trim() || !body.trim()} loading={save.isPending}
            onClick={() => save.mutate({
              key: t.key, subject, body, copy_host: copyHost, copy_area_supervisor: copySupervisor,
            })}>
            Save
          </Button>
        </div>
      </div>

      {actionError && (
        <p role="alert" className="mt-3 rounded-md bg-danger-soft px-3 py-2 text-xs text-danger-fg">
          {actionError.message}
        </p>
      )}
      {save.isSuccess && !dirty && (
        <p className="mt-3 rounded-md bg-success-soft px-3 py-2 text-xs text-success-fg">Saved.</p>
      )}

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-[1fr_18rem]">
        <div className="space-y-3">
          <FormField label="Subject" hint="One line. Only the placeholders marked “subject” can be used here.">
            <Input value={subject} maxLength={200} onChange={(e) => setSubject(e.target.value)} className="w-full" />
          </FormField>
          <FormField label="Body" hint="Plain text. A blank line starts a new paragraph. A line whose placeholders are all empty is left out.">
            <Textarea value={body} maxLength={10000} rows={18} onChange={(e) => setBody(e.target.value)}
              className="w-full resize-y font-mono text-xs" spellCheck={false} />
          </FormField>
          <div className="flex flex-wrap gap-x-6 gap-y-2">
            {copyHost !== null && (
              <label className="inline-flex items-center gap-2 text-sm text-fg-secondary">
                <Checkbox checked={copyHost} onChange={(e) => setCopyHost(e.target.checked)} />
                Copy to the Host
              </label>
            )}
            {copySupervisor !== null && (
              <label className="inline-flex items-center gap-2 text-sm text-fg-secondary">
                <Checkbox checked={copySupervisor} onChange={(e) => setCopySupervisor(e.target.checked)} />
                Copy to the area supervisor (VMS Admin → Zones)
              </label>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="secondary" icon={<Eye className="h-4 w-4" />}
              loading={preview.isPending} disabled={preview.isPending}
              onClick={() => preview.mutate(draft)}>
              Preview
            </Button>
            <Button size="sm" variant="secondary" icon={<Send className="h-4 w-4" />}
              loading={test.isPending} disabled={test.isPending}
              onClick={() => test.mutate(draft)}>
              Send test to me
            </Button>
          </div>
          {test.data && (
            <p className={`rounded-md px-3 py-2 text-xs ${test.data.delivered ? 'bg-success-soft text-success-fg' : 'bg-danger-soft text-danger-fg'}`}>
              {test.data.detail}
            </p>
          )}
        </div>

        <div>
          <p className="text-xs font-medium text-fg-secondary">Placeholders</p>
          <ul className="mt-1 space-y-1.5" aria-label="Placeholders">
            {t.placeholders.map((p) => (
              <li key={p.name} className="text-xs">
                <code className="rounded bg-surface-subtle px-1 font-mono text-fg">{`{{${p.name}}}`}</code>
                {p.in_subject && <Badge variant="neutral" className="ml-1">subject</Badge>}
                <p className="text-fg-muted">{p.description}</p>
              </li>
            ))}
          </ul>
        </div>
      </div>

      {preview.data && (
        <div className="mt-5">
          <p className="text-xs font-medium text-fg-secondary">Preview with sample values</p>
          <p className="mt-1 text-sm"><span className="text-fg-muted">Subject: </span>{preview.data.subject}</p>
          <div className="mt-2 grid grid-cols-1 gap-3 xl:grid-cols-2">
            {/* sandbox="" : no scripts, no forms, no navigation from the preview. */}
            <iframe title="HTML email preview" sandbox="" srcDoc={preview.data.html}
              className="h-[32rem] w-full rounded-md border border-line bg-white" />
            <pre className="h-[32rem] overflow-auto whitespace-pre-wrap rounded-md border border-line bg-surface-subtle p-3 text-xs text-fg">
              {preview.data.text}
            </pre>
          </div>
        </div>
      )}
    </Card>
  )
}

// ── Logo ─────────────────────────────────────────────────────────────────────

function LogoCard() {
  const { data: logo, isLoading } = useEmailLogo()
  const upload = useSetEmailLogo()
  const remove = useDeleteEmailLogo()
  const [fileError, setFileError] = useState<string | null>(null)
  const dlg = useConfirmDialog()

  const onFile = (file: File | undefined) => {
    setFileError(null)
    if (!file) return
    if (file.size > MAX_LOGO_BYTES) { setFileError('The logo must be 200 KB or smaller.'); return }
    if (!['image/png', 'image/jpeg'].includes(file.type)) {
      setFileError('The logo must be a PNG or JPEG image (SVG is not accepted).')
      return
    }
    const reader = new FileReader()
    reader.onload = () => {
      const url = String(reader.result ?? '')
      upload.mutate(url.slice(url.indexOf(',') + 1))
    }
    reader.onerror = () => setFileError('The file could not be read.')
    reader.readAsDataURL(file)
  }

  const err = fileError ?? upload.error?.message ?? remove.error?.message

  return (
    <Card inset className="mt-4 flex flex-wrap items-center gap-4 p-4">
      {dlg.dialog}
      <div className="flex h-16 w-48 items-center justify-center rounded-md border border-line bg-white">
        {logo
          ? <img src={`data:${logo.content_type};base64,${logo.data_base64}`} alt="Email logo" className="max-h-14 max-w-44" />
          : <span className="flex items-center gap-1 text-xs text-fg-muted"><ImageOff className="h-4 w-4" />{isLoading ? 'Loading…' : 'No logo'}</span>}
      </div>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-fg">Logo</p>
        <p className="text-xs text-fg-muted">
          PNG or JPEG, at most 200 KB (SVG is not accepted). Shown on top of the HTML emails, sent with the
          email itself (not loaded from the internet). {logo && `Current: ${logo.content_type}, ${Math.ceil(logo.size / 1024)} KB.`}
        </p>
        {err && <p role="alert" className="mt-1 text-xs text-danger-fg">{err}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <label className="inline-flex items-center gap-1.5 text-xs text-fg-secondary">
          <Upload className="h-4 w-4" />
          <span className="sr-only">Upload logo</span>
          <FileInput accept="image/png,image/jpeg" aria-label="Upload logo" disabled={upload.isPending}
            onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = '' }} />
        </label>
        {logo && (
          <Button size="sm" variant="secondary" disabled={remove.isPending}
            onClick={() => dlg.ask({
              title: 'Remove logo', tone: 'danger',
              message: 'Remove the logo? The emails are then sent without an image.',
              confirmLabel: 'Remove',
              onConfirm: () => remove.mutate(),
            })}>
            Remove
          </Button>
        )}
      </div>
    </Card>
  )
}
