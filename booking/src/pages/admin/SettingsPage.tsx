/**
 * SettingsPage — /admin/settings
 *
 * Two cards:
 *   1. Booking Rules: slot_minutes, min/max_duration_minutes, advance_days,
 *      default_open_start/end, notify_room_admin toggle, room_admin_emails
 *      (comma-separated text input)
 *   2. Email (SMTP): host, port, user, password (masked), use_tls,
 *      from_email, organizer_mode select
 *
 * Save buttons per card → PUT /admin/config with partial payload.
 */
import { useState, useEffect } from 'react'
import { AlertCircle, Eye, EyeOff } from 'lucide-react'
import { useAdminConfig, useAdminUpdateConfig } from '@/services/api'
import type { BookingRules, SmtpSettings } from '@/lib/types'

import { PageTitle, ActionMessage, Checkbox, FormField, Input, LoadingState, Select, Button, IconButton, Card } from '@uniops/shell'
// ── Helpers ───────────────────────────────────────────────────────────────────

// ── Rules card ────────────────────────────────────────────────────────────────

type RuleKey = 'slot_minutes' | 'min_duration_minutes' | 'max_duration_minutes' | 'advance_days'
  | 'default_open_start' | 'default_open_end'

// Same checks as the server (booking-api crud/config.rules_errors, ISS-0419):
// an empty or negative value, or Min above Max, made every booking fail.
const NUM_RULES: { key: RuleKey; label: string; lowest: number }[] = [
  { key: 'slot_minutes', label: 'Slot Minutes', lowest: 1 },
  { key: 'min_duration_minutes', label: 'Min Duration (minutes)', lowest: 1 },
  { key: 'max_duration_minutes', label: 'Max Duration (minutes)', lowest: 1 },
  { key: 'advance_days', label: 'Advance Booking Days', lowest: 0 },
]
const TIME_RULES: { key: RuleKey; label: string }[] = [
  { key: 'default_open_start', label: 'Default Open Start' },
  { key: 'default_open_end', label: 'Default Open End' },
]

function ruleErrors(form: BookingRules): Partial<Record<RuleKey, string>> {
  const out: Partial<Record<RuleKey, string>> = {}
  for (const { key, label, lowest } of NUM_RULES) {
    const v = form[key] as number | null
    if (v === null || v === undefined || Number.isNaN(v)) out[key] = `${label} is required.`
    else if (!Number.isInteger(v)) out[key] = `${label} must be a whole number.`
    else if (v < lowest) out[key] = lowest === 0 ? `${label} cannot be negative.` : `${label} must be at least ${lowest}.`
  }
  for (const { key, label } of TIME_RULES) {
    const v = form[key] as string | null
    if (!v) out[key] = `${label} is required.`
    else if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(v)) out[key] = `${label} must be a time (HH:MM).`
  }
  const lo = form.min_duration_minutes, hi = form.max_duration_minutes
  if (!out.min_duration_minutes && !out.max_duration_minutes && lo !== null && hi !== null && lo > hi) {
    out.min_duration_minutes = 'Min Duration (minutes) cannot be greater than Max Duration (minutes).'
  }
  const start = form.default_open_start, end = form.default_open_end
  if (!out.default_open_start && !out.default_open_end && start && end && start >= end) {
    out.default_open_start = 'Default Open Start must be before Default Open End.'
  }
  return out
}

interface RulesCardProps {
  rules: BookingRules
  onSave: (rules: BookingRules) => Promise<void>
  saving: boolean
}

function RulesCard({ rules: initialRules, onSave, saving }: RulesCardProps) {
  const [form, setForm] = useState<BookingRules>(initialRules)
  const [emailsRaw, setEmailsRaw] = useState(
    (initialRules.room_admin_emails ?? []).join(', '),
  )
  const [success, setSuccess] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [fieldErrors, setFieldErrors] = useState<Partial<Record<RuleKey, string>>>({})

  useEffect(() => {
    setForm(initialRules)
    setEmailsRaw((initialRules.room_admin_emails ?? []).join(', '))
  }, [initialRules])

  function setNum(key: keyof BookingRules, val: string) {
    setForm((f) => ({ ...f, [key]: val === '' ? null : Number(val) }))
  }

  function setStr(key: keyof BookingRules, val: string) {
    setForm((f) => ({ ...f, [key]: val || null }))
  }

  async function handleSave() {
    setSuccess(false)
    setError(null)
    const problems = ruleErrors(form)
    setFieldErrors(problems)
    if (Object.keys(problems).length > 0) {
      setError(Object.values(problems).join(' '))
      return
    }
    const emails = emailsRaw
      .split(',')
      .map((e) => e.trim())
      .filter(Boolean)
    try {
      await onSave({ ...form, room_admin_emails: emails })
      setSuccess(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    }
  }

  return (
    <Card>
      <div className="px-6 py-4 border-b border-line-subtle">
        <h2 className="text-sm font-semibold text-fg">Booking Rules</h2>
      </div>
      <div className="px-6 py-5 space-y-4">
        {success && <ActionMessage tone="success" onDismiss={() => setSuccess(false)}>Rules saved.</ActionMessage>}
        {error && <ActionMessage tone="error" onDismiss={() => setError(null)}>{error}</ActionMessage>}

        <div className="grid grid-cols-2 gap-4">
          <FormField label="Slot Minutes" hint="Meeting start/end granularity" error={fieldErrors.slot_minutes}>
            <Input
              type="number" min={5} max={60}
              value={form.slot_minutes ?? ''}
              onChange={(e) => setNum('slot_minutes', e.target.value)}
              placeholder="30"
            />
          </FormField>
          <FormField label="Min Duration (minutes)" error={fieldErrors.min_duration_minutes}>
            <Input
              type="number" min={1}
              value={form.min_duration_minutes ?? ''}
              onChange={(e) => setNum('min_duration_minutes', e.target.value)}
              placeholder="30"
            />
          </FormField>
          <FormField label="Max Duration (minutes)" error={fieldErrors.max_duration_minutes}>
            <Input
              type="number" min={1}
              value={form.max_duration_minutes ?? ''}
              onChange={(e) => setNum('max_duration_minutes', e.target.value)}
              placeholder="480"
            />
          </FormField>
          <FormField label="Advance Booking Days" hint="How far ahead users can book" error={fieldErrors.advance_days}>
            <Input
              type="number" min={0}
              value={form.advance_days ?? ''}
              onChange={(e) => setNum('advance_days', e.target.value)}
              placeholder="30"
            />
          </FormField>
          <FormField label="Default Open Start" error={fieldErrors.default_open_start}>
            <Input
              type="time"
              value={form.default_open_start ?? ''}
              onChange={(e) => setStr('default_open_start', e.target.value)}
            />
          </FormField>
          <FormField label="Default Open End" error={fieldErrors.default_open_end}>
            <Input
              type="time"
              value={form.default_open_end ?? ''}
              onChange={(e) => setStr('default_open_end', e.target.value)}
            />
          </FormField>
        </div>

        <div className="flex items-center gap-3">
          <Checkbox
            id="notify_room_admin"
           
            checked={!!form.notify_room_admin}
            onChange={(e) => setForm((f) => ({ ...f, notify_room_admin: e.target.checked }))}
           
          />
          <label htmlFor="notify_room_admin" className="text-sm text-fg-secondary">
            Notify room admin when a booking is made or cancelled
          </label>
        </div>

        {form.notify_room_admin && (
          <FormField
            label="Room Admin Emails"
            hint="Comma-separated list of email addresses"
          >
            <Input
              type="text"
              value={emailsRaw}
              onChange={(e) => setEmailsRaw(e.target.value)}
              placeholder="admin@example.com, facilities@example.com"
            />
          </FormField>
        )}
      </div>
      <div className="px-6 py-4 border-t border-line-subtle flex justify-end">
        <Button size="sm"
          type="button"
          onClick={handleSave}
          disabled={saving}
         
          loading={saving}
        >
          Save Rules
        </Button>
      </div>
    </Card>
  )
}

// ── SMTP card ─────────────────────────────────────────────────────────────────

interface SmtpCardProps {
  smtp: SmtpSettings
  organizerMode: 'system' | 'initiator'
  onSave: (smtp: SmtpSettings, mode: 'system' | 'initiator') => Promise<void>
  saving: boolean
}

function SmtpCard({ smtp: initialSmtp, organizerMode: initialMode, onSave, saving }: SmtpCardProps) {
  const [form, setForm] = useState<SmtpSettings>(initialSmtp)
  const [mode, setMode] = useState<'system' | 'initiator'>(initialMode)
  const [showPw, setShowPw] = useState(false)
  const [success, setSuccess] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setForm(initialSmtp)
    setMode(initialMode)
  }, [initialSmtp, initialMode])

  function setStr(key: keyof SmtpSettings, val: string) {
    setForm((f) => ({ ...f, [key]: val || null }))
  }

  async function handleSave() {
    setSuccess(false)
    setError(null)
    try {
      await onSave(form, mode)
      setSuccess(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    }
  }

  return (
    <Card>
      <div className="px-6 py-4 border-b border-line-subtle">
        <h2 className="text-sm font-semibold text-fg">Email (SMTP)</h2>
      </div>
      <div className="px-6 py-5 space-y-4">
        {success && <ActionMessage tone="success" onDismiss={() => setSuccess(false)}>Settings saved.</ActionMessage>}
        {error && <ActionMessage tone="error" onDismiss={() => setError(null)}>{error}</ActionMessage>}

        <div className="grid grid-cols-2 gap-4">
          <div className="col-span-2 sm:col-span-1">
            <FormField label="SMTP Host">
              <Input
                type="text"
                value={form.host ?? ''}
                onChange={(e) => setStr('host', e.target.value)}
                placeholder="smtp.example.com"
              />
            </FormField>
          </div>
          <FormField label="Port">
            <Input
              type="number"
              value={form.port ?? ''}
              onChange={(e) => setForm((f) => ({ ...f, port: e.target.value ? Number(e.target.value) : null }))}
              placeholder="587"
            />
          </FormField>
          <FormField label="Username">
            <Input
              type="text"
              value={form.user ?? ''}
              onChange={(e) => setStr('user', e.target.value)}
              placeholder="user@example.com"
              autoComplete="off"
            />
          </FormField>
          <FormField label="Password">
            <div className="relative">
              <Input
                type={showPw ? 'text' : 'password'}
                value={form.password ?? ''}
                onChange={(e) => setStr('password', e.target.value)}
                className="pr-9"
                placeholder={form.password ? '••••••••' : 'Enter password'}
                autoComplete="new-password"
              />
              <IconButton variant="subtle" size="icon-xs"
                type="button"
                onClick={() => setShowPw((s) => !s)}
                className="absolute right-1.5 top-1/2 -translate-y-1/2"
                label={showPw ? 'Hide password' : 'Show password'} icon={showPw ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              />
            </div>
          </FormField>
          <FormField label="From Email">
            <Input
              type="email"
              value={form.from_email ?? ''}
              onChange={(e) => setStr('from_email', e.target.value)}
              placeholder="booking@example.com"
            />
          </FormField>
        </div>

        <div className="flex items-center gap-3">
          <Checkbox
            id="use_tls"
           
            checked={!!form.use_tls}
            onChange={(e) => setForm((f) => ({ ...f, use_tls: e.target.checked }))}
           
          />
          <label htmlFor="use_tls" className="text-sm text-fg-secondary">Use TLS</label>
        </div>

        <FormField
          label="Organizer Mode"
          hint={
            mode === 'system'
              ? 'System mailbox: invites sent from the system address.'
              : 'Meeting organizer: shows as sent on behalf of the organizer.'
          }
        >
          <Select
            value={mode}
            onChange={(e) => setMode(e.target.value as 'system' | 'initiator')}
            className="w-full"
          >
            <option value="system">System mailbox</option>
            <option value="initiator">Meeting organizer</option>
          </Select>
        </FormField>
      </div>
      <div className="px-6 py-4 border-t border-line-subtle flex justify-end">
        <Button size="sm"
          type="button"
          onClick={handleSave}
          disabled={saving}
         
          loading={saving}
        >
          Save Email Settings
        </Button>
      </div>
    </Card>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

export default function SettingsPage() {
  const { data: config, isLoading, error } = useAdminConfig()
  const rulesMut = useAdminUpdateConfig()
  const smtpMut = useAdminUpdateConfig()

  async function handleRulesSave(rules: BookingRules) {
    await rulesMut.mutateAsync({ rules })
  }

  async function handleSmtpSave(smtp: SmtpSettings, organizer_mode: 'system' | 'initiator') {
    await smtpMut.mutateAsync({ smtp_settings: smtp, organizer_mode })
  }

  if (isLoading) {
    return (
      <LoadingState label="Loading settings…" className="h-full" />
    )
  }

  if (error || !config) {
    return (
      <div className="flex items-center gap-2 m-6 rounded-md border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
        <AlertCircle className="h-4 w-4 shrink-0" />
        Failed to load settings. Please refresh.
      </div>
    )
  }

  const defaultRules: BookingRules = {
    slot_minutes: null,
    min_duration_minutes: null,
    max_duration_minutes: null,
    advance_days: null,
    default_open_start: null,
    default_open_end: null,
    notify_room_admin: null,
    room_admin_emails: [],
  }

  const defaultSmtp: SmtpSettings = {
    host: null,
    port: null,
    user: null,
    password: null,
    use_tls: null,
    from_email: null,
  }

  const rules: BookingRules = { ...defaultRules, ...(config.rules ?? {}) }
  const smtp: SmtpSettings = { ...defaultSmtp, ...(config.smtp_settings ?? {}) }

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        <div className="max-w-2xl space-y-6">
          <PageTitle>Settings</PageTitle>
          <RulesCard
            rules={rules}
            onSave={handleRulesSave}
            saving={rulesMut.isPending}
          />
          <SmtpCard
            smtp={smtp}
            organizerMode={config.organizer_mode}
            onSave={handleSmtpSave}
            saving={smtpMut.isPending}
          />
        </div>
      </div>
    </div>
  )
}
