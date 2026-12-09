/**
 * Behaviour parameters.
 *
 * What the module chases and when. The statutory limits themselves are not
 * here and cannot be — they are set in law.
 */
import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiError } from '@/lib/api'
import { PageHeader, SectionTitle } from '@/components/ui'

interface Config {
  capa_remind_before_days: number
  capa_escalate_supervisor_days: number
  capa_escalate_manager_days: number
  cert_warn_days: number[]
  allow_anonymous_report: boolean
  statutory_scan_interval_minutes: number
  jhsc_minutes_template_code: string | null
  certificate_heading: string | null
  certificate_body: string | null
  certificate_signatory: string | null
  lost_time_rules: { guidance?: string; cost?: Record<string, number | string | null> } | null
  communication_retention_days: number
  supervisors_see_section_b: boolean
}

interface Template { id: string; code: string; name: string; category: string }

/** The server's keys (services/incident_cost.RATES), in HSE's words. */
const COST_RATES: [string, string][] = [
  ['employee_wage', "Employee's wage, $ an hour"],
  ['investigator_wage', "Investigator's wage, $ an hour"],
  // ★ UAT 20 (c20-cost): each investigation is timed now; this is for one that was not.
  ['investigation_hours', 'Hours an investigation takes, when it was not timed'],
  ['office_rate', 'Office rate, $ an hour'],
  ['office_hours', 'Office hours every incident takes'],
]

export default function RulesPage() {
  const queryClient = useQueryClient()
  const { data } = useQuery({
    queryKey: ['settings', 'config'],
    queryFn: () => api.get<Config>('/api/v1/settings/config'),
  })
  const templates = useQuery({
    queryKey: ['form-templates'],
    queryFn: () => api.get<Template[]>('/api/v1/forms/templates'),
  })
  const [form, setForm] = useState<Config | null>(null)
  useEffect(() => { if (data) setForm(data) }, [data])

  const save = useMutation({
    mutationFn: (body: Partial<Config>) => api.put('/api/v1/settings/config', body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['settings', 'config'] })
      void queryClient.invalidateQueries({ queryKey: ['section-b-access'] })
    },
  })

  if (!form) return <p className="p-4 text-sm text-neutral-500">Loading…</p>
  const num = 'min-h-[44px] w-24 rounded-lg border border-neutral-300 px-2.5 text-sm tabular-nums'

  return (
    <div className="p-4">
      <PageHeader title="Rules" subtitle="When the module chases things. The 48-hour, three-business-day and 21-day limits are set in law and are not editable — only the holiday list the business-day count depends on is maintained, and that is done centrally." />

      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <h2 className="text-sm font-semibold text-neutral-900">Corrective actions</h2>
        <p className="mb-3 text-xs text-neutral-500">
          A reminder goes to the owner first. Later steps widen the audience.
        </p>
        <Row label="Remind the owner this many days before it is due">
          <input type="number" min={0} max={90} className={num}
                 value={form.capa_remind_before_days}
                 onChange={(e) => setForm({ ...form, capa_remind_before_days: +e.target.value })} />
        </Row>
        <Row label="Bring in the supervisor after this many days overdue">
          <input type="number" min={1} max={180} className={num}
                 value={form.capa_escalate_supervisor_days}
                 onChange={(e) => setForm({ ...form, capa_escalate_supervisor_days: +e.target.value })} />
        </Row>
        <Row label="Escalate to the HSE Manager after this many days overdue">
          <input type="number" min={1} max={365} className={num}
                 value={form.capa_escalate_manager_days}
                 onChange={(e) => setForm({ ...form, capa_escalate_manager_days: +e.target.value })} />
        </Row>
      </section>

      {/* ★ Round 12, Q16: "How long should emails be kept?" — 21 days, here. */}
      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <h2 className="text-sm font-semibold text-neutral-900">Emails</h2>
        <p className="mb-3 text-xs text-neutral-500">
          Emails can carry injury details and what somebody wrote in feedback. After this many days
          what an email said is removed; who it went to, about which record and when is kept for good,
          under Settings → Communications and on the record.
        </p>
        <Row label="Keep what an email said for this many days (0 keeps it for good)">
          <input type="number" min={0} max={3650} className={num}
                 value={form.communication_retention_days}
                 onChange={(e) => setForm({ ...form, communication_retention_days: +e.target.value })} />
        </Row>
      </section>

      {/* ★ UAT 13, question E: "leave it off the supervisor view for now but
          make it an option under the rules section so that it can be turned on
          at a later date." */}
      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <h2 className="text-sm font-semibold text-neutral-900">Section B (medical)</h2>
        <p className="mb-3 text-xs text-neutral-500">
          Section B carries allergies, medication and medical history. HSE and first aiders always
          see it. Turned on, supervisors and area supervisors see and fill it in too, on the report,
          the incident and the investigation.
        </p>
        <Row label="Supervisors see Section B">
          <input type="checkbox" className="h-4 w-4" checked={form.supervisors_see_section_b}
                 onChange={(e) => setForm({ ...form, supervisors_see_section_b: e.target.checked })} />
        </Row>
      </section>

      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <h2 className="mb-3 text-sm font-semibold text-neutral-900">Reporting</h2>
        <Row label="Allow anonymous incident reports">
          <input type="checkbox" className="h-4 w-4" checked={form.allow_anonymous_report}
                 onChange={(e) => setForm({ ...form, allow_anonymous_report: e.target.checked })} />
        </Row>
        <Row label="Check deadlines every this many minutes (0 turns the sweep off)">
          <input type="number" min={0} max={1440} className={num}
                 value={form.statutory_scan_interval_minutes}
                 onChange={(e) => setForm({ ...form, statutory_scan_interval_minutes: +e.target.value })} />
        </Row>

        {/* The minutes are a form, built in Forms like any other, so the
            headings can change as the committee's practice does without a
            release. Meetings already written keep the wording they were
            written on — changing this changes the next meeting, not the last. */}
        <Row label="The form JHSC minutes are written on">
          <select
            className="h-10 min-w-0 rounded-lg border border-neutral-300 px-2 text-sm"
            value={form.jhsc_minutes_template_code ?? ''}
            onChange={(e) => setForm({
              ...form, jhsc_minutes_template_code: e.target.value })}
          >
            <option value="">A plain text box (what it was)</option>
            {templates.data?.map((t) => (
              <option key={t.id} value={t.code}>{t.name}</option>
            ))}
          </select>
        </Row>
      </section>

      {/* ★ The wording only. Who earned it, which course, when, until when and
          the record number are always on the certificate and are not settings:
          they are what make it evidence rather than decoration. */}
      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <SectionTitle className="mb-1">The certificate for training run here</SectionTitle>
        <p className="mb-3 max-w-[68ch] text-xs text-neutral-500">
          Your words on your own paper. The name, the course, the dates and the
          record number are on it whatever you put here.
        </p>
        <Row label="Heading">
          <input
            className="h-10 min-w-0 flex-1 rounded-lg border border-neutral-300 px-2 text-sm"
            placeholder="Certificate of Training"
            value={form.certificate_heading ?? ''}
            onChange={(e) => setForm({ ...form, certificate_heading: e.target.value })} />
        </Row>
        <Row label="Line under the name">
          <input
            className="h-10 min-w-0 flex-1 rounded-lg border border-neutral-300 px-2 text-sm"
            placeholder="has completed the following training to the standard required."
            value={form.certificate_body ?? ''}
            onChange={(e) => setForm({ ...form, certificate_body: e.target.value })} />
        </Row>
        <Row label="Signed by">
          <input
            className="h-10 min-w-0 flex-1 rounded-lg border border-neutral-300 px-2 text-sm"
            placeholder="Health, Safety and Environment"
            value={form.certificate_signatory ?? ''}
            onChange={(e) => setForm({ ...form, certificate_signatory: e.target.value })} />
        </Row>
      </section>

      {/* ★ How to tell lost time from medical aid, in HSE's own words.
          Asked twice across two rounds and answered "use WSIB wording for lost
          time". Nothing here classifies an injury — the reporter picks it from
          the twelve options on the form — so whether it is picked correctly
          depends entirely on whether they know the test. The text is not
          written into the product because it is a regulatory definition, and
          one invented here would be wrong in a compliance system and cited as
          if it were right. */}
      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <SectionTitle className="mb-1">When an injury counts as lost time</SectionTitle>
        <p className="mb-3 max-w-[68ch] text-xs text-neutral-500">
          Shown to whoever is reporting an injury, beside the choice. Put WSIB's
          test here in your own words, including the cases people get wrong —
          modified duties, reduced pay, the day of the accident itself. Left
          empty, nothing is shown and the reporter is guessing.
        </p>
        <textarea
          rows={4}
          className="w-full rounded-lg border border-neutral-300 p-2 text-sm"
          placeholder="Lost time means…"
          value={form.lost_time_rules?.guidance ?? ''}
          onChange={(e) => setForm({
            ...form,
            lost_time_rules: { ...(form.lost_time_rules ?? {}), guidance: e.target.value },
          })} />
      </section>

      {/* ★ UAT 19 (SF-15): "the lost-time hours and incident cost was
          answered on the last round." HSE's numbers for the Estimated Incident
          Cost on the dashboard: hours lost × the employee's wage, plus the
          investigation's hours × the investigator's wage, plus the office time
          every incident takes × the office rate. */}
      <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
        <SectionTitle className="mb-1">Estimated Incident Cost</SectionTitle>
        <p className="mb-3 max-w-[68ch] text-xs text-neutral-500">
          Every incident costs the office time. An incident that was investigated also
          costs its investigation: the time from Start the investigation to Save and sign,
          or the hours HSE entered on the incident; the hours below are used only for an
          investigation that was not timed. A lost-time injury also costs the hours lost
          (entered on the injury by HSE) at the employee&rsquo;s wage. Until all five are
          set the dashboard does not estimate.
        </p>
        {COST_RATES.map(([key, label]) => (
          <Row key={key} label={label}>
            <input type="number" min={0} step="0.01" className={num}
                   value={form.lost_time_rules?.cost?.[key] ?? ''}
                   onChange={(e) => setForm({
                     ...form,
                     lost_time_rules: {
                       ...(form.lost_time_rules ?? {}),
                       cost: { ...(form.lost_time_rules?.cost ?? {}),
                               [key]: e.target.value === '' ? null : Number(e.target.value) },
                     },
                   })} />
          </Row>
        ))}
      </section>

      <RatesMath />

      {save.isError && (
        <p className="mb-2 rounded-lg bg-danger-50 px-3 py-2 text-sm text-danger-700">
          {(save.error as ApiError).message}
        </p>
      )}
      {save.isSuccess && !save.isPending && (
        <p className="mb-2 rounded-lg bg-success-50 px-3 py-2 text-sm text-success-700">Saved.</p>
      )}
      <button
        type="button"
        disabled={save.isPending}
        onClick={() => { if (!save.isPending) save.mutate(form) }}
        className="min-h-[44px] w-full rounded-lg bg-primary-600 text-sm font-semibold text-white disabled:opacity-50 sm:w-auto sm:px-6"
      >
        {save.isPending ? 'Saving…' : 'Save'}
      </button>
    </div>
  )
}

interface RatesHeadline {
  year: number; medical: number; lost_time: number; recordable: number
  rir: number | null; dart_rate: number | null; lost_time_rate: number | null
  hours_worked?: number | null; dart?: number
  capa_total?: number; capa_closed?: number; capa_closure_rate?: number | null
}

/**
 * ★ UAT 22 (c22-other): "on the rules register, show the math on how
 * Recordable incident rate is calculated as well as the math on how the DART
 * rate is calculated." This year's figures, from the dashboard's own call, so
 * the numbers here are the ones the dashboard used. Nothing to set.
 */
function RatesMath() {
  const q = useQuery({
    queryKey: ['dashboard', ''],
    queryFn: () => api.get<{ headline: RatesHeadline }>('/api/v1/dashboard'),
  })
  const h = q.data?.headline
  const n = (v: number | null | undefined) => (v ?? 0).toLocaleString()
  const hours = h?.hours_worked ? h.hours_worked.toLocaleString() : null
  const rate = (count: number, r: number | null) => hours
    ? <>{n(count)} × 200,000 ÷ {hours} hours = <b>{r ?? '—'}</b></>
    : <>needs the hours worked (Settings → Hours worked)</>
  const dart = h?.dart ?? 0
  const molOnly = h ? h.recordable - dart : 0
  return (
    <section className="mb-4 rounded-xl border border-neutral-200 bg-white p-4">
      <SectionTitle className="mb-1">How the dashboard&rsquo;s rates are worked out</SectionTitle>
      <p className="mb-3 max-w-[68ch] text-xs text-neutral-500">
        Nothing to set here. The figures are this year&rsquo;s, as on the dashboard: incidents sent (not drafts)
        that happened this year, plant time, and the hours worked entered for this year so far.
        200,000 hours is 100 people working a year.
      </p>
      {q.isPending && <p className="text-sm text-neutral-500">Loading…</p>}
      {q.isError && <p className="text-sm text-danger-700">Could not load this year&rsquo;s figures.</p>}
      {h && (
        <dl className="flex flex-col gap-3 text-sm text-neutral-700">
          <div>
            <dt className="font-semibold text-neutral-900">Recordable incident rate</dt>
            <dd className="mt-0.5">
              Recordable incidents × 200,000 ÷ hours worked. Recordable = medical aid ({n(h.medical)})
              + lost time ({n(h.lost_time)}) + any other incident reported to the Ministry of Labour ({n(molOnly)})
              = {n(h.recordable)}.
            </dd>
            <dd className="mt-0.5 tabular-nums">{h.year}: {rate(h.recordable, h.rir)}</dd>
          </div>
          <div>
            <dt className="font-semibold text-neutral-900">DART rate (no longer on the dashboard)</dt>
            <dd className="mt-0.5">
              DART cases × 200,000 ÷ hours worked. DART cases, as counted here = medical aid ({n(h.medical)})
              + lost time ({n(h.lost_time)}) = {n(dart)}.
            </dd>
            <dd className="mt-0.5 tabular-nums">{h.year}: {rate(dart, h.dart_rate)}</dd>
            <dd className="mt-1 max-w-[68ch] text-xs text-neutral-500">
              {molOnly === 0
                ? `The two rates are the same this year because every recordable incident is a medical aid or lost time injury — no other incident was reported to the Ministry of Labour — so both count the same ${n(dart)} incidents over the same hours. `
                : `The recordable rate counts ${n(molOnly)} more: incidents reported to the Ministry of Labour that are not a medical aid or lost time injury. `}
              DART usually means days away, restricted duty or job transfer. A medical aid injury with no time off and
              no modified duties is recordable but not usually a DART case; this module does not record restricted
              duty on the incident, so it counts every medical aid injury as DART.
            </dd>
          </div>
          <div>
            <dt className="font-semibold text-neutral-900">Lost time rate</dt>
            <dd className="mt-0.5 tabular-nums">{h.year}: {rate(h.lost_time, h.lost_time_rate)}</dd>
          </div>
          <div>
            <dt className="font-semibold text-neutral-900">Annual Corrective Action Closure Rate</dt>
            <dd className="mt-0.5">
              Corrective actions closed ÷ corrective actions raised × 100. Raised: every corrective action raised
              this year (by the day it was raised, plant time), cancelled ones left out. Closed: those of them closed
              today — closed means closed (verified where that is asked for), not just marked done by the owner.
            </dd>
            <dd className="mt-0.5 tabular-nums">
              {h.year}: {(h.capa_total ?? 0) > 0
                ? <>{n(h.capa_closed)} ÷ {n(h.capa_total)} × 100 = <b>{h.capa_closure_rate}%</b></>
                : 'no corrective action raised yet'}
            </dd>
          </div>
        </dl>
      )}
    </section>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex min-h-[44px] flex-wrap items-center justify-between gap-3 border-b border-neutral-100 py-2 last:border-b-0">
      <span className="min-w-0 flex-1 text-sm text-neutral-700">{label}</span>
      {children}
    </label>
  )
}
