import { useEffect, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { Copy, Download, Rocket, UserPlus } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  Alert, Badge, Button, Card, Checkbox, ConfirmDialog, EmptyState, FormField, Input, LoadingState, Modal, PageHeader,
  SearchInput, Section, Select, SortTh, Stat, TBody, THead, Table, TableScroll, Td, Textarea, Th, Toolbar, Tr,
  useSortableRows,
} from '@uniops/shell'
import { formatDate } from '@/lib/utils'
import {
  type Candidate, CYCLE_TYPE_LABEL, type CycleDetail, type CycleInput, type EmployeeHit, FORM_LABEL, type HrReviewRow,
  type PopulationRules, cycleApi, reviewListQuery, useCycle, useDepartments, useHrReviews, useJobTitles,
} from '@/lib/performance'
import { CycleStatus } from './CyclesPage'
import { ReviewStatus } from './components/StageBadge'
import { EmployeePicker } from './components/EmployeePicker'

export default function CyclePage() {
  const { id } = useParams()
  const { data: c, isLoading, error } = useCycle(id)
  if (isLoading) return <LoadingState />
  if (error || !c) return <Alert tone="danger">{(error as Error)?.message ?? 'Cycle not found'}</Alert>
  return (
    <>
      <PageHeader title={c.name} meta={<CycleStatus status={c.status} />}
        description={`${CYCLE_TYPE_LABEL[c.type]} · ${formatDate(c.period_start)} – ${formatDate(c.period_end)}`}
        actions={<CycleActions c={c} />} />
      {c.status_reason && <Alert tone="neutral" className="mb-4">{c.status === 'cancelled' ? 'Cancelled' : 'Closed'}: {c.status_reason}</Alert>}
      {c.status === 'draft' ? <Draft key={c.id} c={c} /> : <Running c={c} />}
    </>
  )
}

// ── Actions ──────────────────────────────────────────────────────────────────

function CycleActions({ c }: { c: CycleDetail }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [dialog, setDialog] = useState<null | 'launch' | 'cancel' | 'close' | 'extend' | 'add'>(null)
  const copy = useMutation({
    mutationFn: () => cycleApi.copy(c.id),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ['perf'] }); navigate(`/performance/cycles/${r.id}`) },
  })
  const done = () => { setDialog(null); qc.invalidateQueries({ queryKey: ['perf'] }) }
  const blocked = c.preview?.counts.blocked ?? 0
  return (
    <div className="flex flex-wrap gap-2">
      {c.status === 'draft' && (
        <Button size="md" disabled={blocked > 0 || !c.preview?.counts.total} onClick={() => setDialog('launch')}
          title={blocked ? 'Fix or exclude the blocked employees first' : undefined}>
          <Rocket className="h-4 w-4" />Launch
        </Button>
      )}
      {c.status === 'launched' && <>
        <Button variant="secondary" size="md" onClick={() => setDialog('add')}><UserPlus className="h-4 w-4" />Add employee</Button>
        <Button variant="secondary" size="md" onClick={() => setDialog('extend')}>Change due dates</Button>
        <Button variant="secondary" size="md" onClick={() => setDialog('close')}>Close cycle</Button>
      </>}
      <Button variant="secondary" size="md" disabled={copy.isPending} onClick={() => copy.mutate()}><Copy className="h-4 w-4" />Copy to next period</Button>
      {(c.status === 'draft' || c.status === 'launched') && <Button variant="secondary" size="md" onClick={() => setDialog('cancel')}>Cancel cycle</Button>}
      {dialog === 'launch' && <LaunchDialog c={c} onClose={() => setDialog(null)} onDone={done} />}
      {dialog === 'cancel' && <ReasonDialog title="Cancel cycle" confirm="Cancel cycle" onClose={() => setDialog(null)}
        message={c.status === 'launched' ? 'Every open review in it is withdrawn; what was written is kept.' : 'The draft is kept, marked cancelled.'}
        onConfirm={async (reason) => { await cycleApi.cancel(c.id, reason); done() }} />}
      {dialog === 'close' && <CloseDialog c={c} onClose={() => setDialog(null)} onDone={done} />}
      {dialog === 'extend' && <ExtendDialog c={c} onClose={() => setDialog(null)} onDone={done} />}
      {dialog === 'add' && <AddDialog c={c} onClose={() => setDialog(null)} onDone={done} />}
      {copy.error && <span className="text-sm text-danger-fg">{(copy.error as Error).message}</span>}
    </div>
  )
}

// A launch creates a review, a task and (by default) an e-mail per person:
// above this many people it asks for one more deliberate tick.
const LARGE_LAUNCH = 25

function LaunchDialog({ c, onClose, onDone }: { c: CycleDetail; onClose: () => void; onDone: () => void }) {
  const n = c.preview?.counts.total ?? 0
  const [sure, setSure] = useState(false)
  return (
    <ConfirmDialog tone="primary" title="Launch cycle" confirmLabel={`Launch ${n} reviews`} onClose={onClose}
      confirmDisabled={n >= LARGE_LAUNCH && !sure}
      message={`Creates ${n} reviews. Each reviewer gets a Task Inbox task and an e-mail. Reviewers and department managers are recorded now; after launch, people and dates change only through Add employee and Change due dates.`}
      onConfirm={async () => { await cycleApi.launch(c.id); onDone() }}>
      {n >= LARGE_LAUNCH && (
        <Checkbox label={`Yes, start ${n} reviews and send the reviewers their tasks`} checked={sure} onChange={(e) => setSure(e.target.checked)} />
      )}
    </ConfirmDialog>
  )
}

function ReasonDialog({ title, confirm, message, onClose, onConfirm }: {
  title: string; confirm: string; message: string; onClose: () => void; onConfirm: (reason: string) => Promise<void>
}) {
  const [reason, setReason] = useState('')
  return (
    <ConfirmDialog title={title} confirmLabel={confirm} message={message} onClose={onClose}
      confirmDisabled={!reason.trim()} onConfirm={() => onConfirm(reason)}>
      <FormField label="Reason" required><Textarea className="w-full" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></FormField>
    </ConfirmDialog>
  )
}

function CloseDialog({ c, onClose, onDone }: { c: CycleDetail; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState('')
  const open = (c.dashboard?.total ?? 0) - (c.dashboard?.done ?? 0) - (c.dashboard?.stages.withdrawn ?? 0)
  return (
    <ConfirmDialog tone={open > 0 ? 'danger' : 'primary'} title="Close cycle" confirmLabel="Close cycle" onClose={onClose}
      confirmDisabled={open > 0 && !reason.trim()}
      message={open > 0
        ? `${open} review(s) are not finished. Closing now marks them Closed — incomplete, at the stage each reached.`
        : 'Every review is finished. The cycle becomes read-only.'}
      onConfirm={async () => { await cycleApi.close(c.id, open > 0, reason); onDone() }}>
      {open > 0 && <FormField label="Reason" required><Textarea className="w-full" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></FormField>}
    </ConfirmDialog>
  )
}

function ExtendDialog({ c, onClose, onDone }: { c: CycleDetail; onClose: () => void; onDone: () => void }) {
  const [d, setD] = useState({ assessment_due: c.assessment_due, share_due: c.share_due, ack_due: c.ack_due })
  return (
    <ConfirmDialog tone="primary" title="Change due dates" confirmLabel="Save dates" onClose={onClose}
      message="Every open review moves to the new date of the stage it is in."
      onConfirm={async () => { await cycleApi.extend(c.id, d); onDone() }}>
      <div className="grid gap-3 sm:grid-cols-3">
        <FormField label="Assessment"><Input type="date" value={d.assessment_due} onChange={(e) => setD({ ...d, assessment_due: e.target.value })} /></FormField>
        <FormField label="Sharing"><Input type="date" value={d.share_due} onChange={(e) => setD({ ...d, share_due: e.target.value })} /></FormField>
        <FormField label="Acknowledgement"><Input type="date" value={d.ack_due} onChange={(e) => setD({ ...d, ack_due: e.target.value })} /></FormField>
      </div>
    </ConfirmDialog>
  )
}

function AddDialog({ c, onClose, onDone }: { c: CycleDetail; onClose: () => void; onDone: () => void }) {
  const [who, setWho] = useState<EmployeeHit | null>(null)
  const [form, setForm] = useState('')
  const add = useMutation({ mutationFn: () => cycleApi.addEmployee(c.id, who!.id, form || null), onSuccess: onDone })
  return (
    <Modal open onClose={onClose} busy={add.isPending} title="Add employee" description="A new hire after probation, or someone transferred in."
      footer={<>
        <Button variant="secondary" size="md" onClick={onClose} disabled={add.isPending}>Cancel</Button>
        <Button size="md" disabled={!who || add.isPending} onClick={() => add.mutate()}>Add</Button>
      </>}>
      <div className="space-y-3">
        <FormField label="Employee" required><EmployeePicker value={who} onChange={setWho} /></FormField>
        <FormField label="Form" hint="Default: the manager form for employees ticked Manager in Staff, else the salaried form.">
          <Select value={form} onChange={(e) => setForm(e.target.value)}>
            <option value="">Default</option>
            <option value="manager">Manager</option>
            <option value="salaried">Salaried</option>
          </Select>
        </FormField>
        {add.error && <Alert tone="danger">{(add.error as Error).message}</Alert>}
      </div>
    </Modal>
  )
}

// ── Draft: settings, people, eligibility (PR-CYC-01..04) ─────────────────────

function toggle(list: string[] | undefined, value: string): string[] {
  const s = new Set(list ?? [])
  if (s.has(value)) s.delete(value); else s.add(value)
  return [...s]
}

function Draft({ c }: { c: CycleDetail }) {
  const qc = useQueryClient()
  const [d, setD] = useState<CycleInput>(() => ({
    name: c.name, type: c.type, period_start: c.period_start, period_end: c.period_end,
    assessment_due: c.assessment_due, share_due: c.share_due, ack_due: c.ack_due,
    population: c.population ?? {}, form_overrides: c.form_overrides ?? {},
  }))
  const [dirty, setDirty] = useState(false)
  const depts = useDepartments()
  const titles = useJobTitles()
  const save = useMutation({
    mutationFn: (body: CycleInput) => cycleApi.update(c.id, body),
    onSuccess: () => { setDirty(false); qc.invalidateQueries({ queryKey: ['perf', 'cycle', c.id] }) },
  })
  const change = (patch: Partial<CycleInput>) => { setD((x) => ({ ...x, ...patch })); setDirty(true) }
  const rules = (patch: Partial<PopulationRules>) => change({ population: { ...d.population, ...patch } })
  // People and form changes apply at once (they change the preview below).
  const applyNow = (patch: Partial<CycleInput>) => { const next = { ...d, ...patch }; setD(next); save.mutate(next) }

  useEffect(() => { if (!dirty) return; const t = setTimeout(() => save.mutate(d), 900); return () => clearTimeout(t) }, [d, dirty]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="space-y-6">
      <Card className="space-y-4 p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">Cycle</h2>
          <span className="text-xs text-fg-muted">{save.isPending ? 'Saving…' : dirty ? 'Not saved yet' : 'Saved'}</span>
        </div>
        {save.error && <Alert tone="danger">{(save.error as Error).message}</Alert>}
        <div className="grid gap-3 md:grid-cols-4">
          <FormField label="Name" required className="md:col-span-2"><Input className="w-full" value={d.name} onChange={(e) => change({ name: e.target.value })} /></FormField>
          <FormField label="Type" required>
            <Select className="w-full" value={d.type} onChange={(e) => change({ type: e.target.value as CycleInput['type'] })}>
              <option value="semi_annual">Semi-annual</option>
              <option value="annual">Annual</option>
              <option value="ad_hoc">Ad hoc</option>
            </Select>
          </FormField>
          <div />
          <FormField label="Review period from" required><Input type="date" value={d.period_start} onChange={(e) => change({ period_start: e.target.value })} /></FormField>
          <FormField label="to" required><Input type="date" value={d.period_end} onChange={(e) => change({ period_end: e.target.value })} /></FormField>
        </div>
        <div className="grid gap-3 md:grid-cols-4">
          <FormField label="Assessment due" required><Input type="date" value={d.assessment_due} onChange={(e) => change({ assessment_due: e.target.value })} /></FormField>
          <FormField label="Sharing due" required><Input type="date" value={d.share_due} onChange={(e) => change({ share_due: e.target.value })} /></FormField>
          <FormField label="Acknowledgement due" required><Input type="date" value={d.ack_due} onChange={(e) => change({ ack_due: e.target.value })} /></FormField>
        </div>
        <p className="text-xs text-fg-muted">Calibration and KPI confirmation come with the weighted form; until then a review goes from the assessment straight to sharing.</p>
      </Card>

      <Card className="space-y-4 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-fg">Who is in it</h2>
          <span className="text-sm font-medium text-fg">{c.preview?.counts.total ?? 0} employees</span>
        </div>
        <p className="text-xs text-fg-muted">Active and on-leave employees from Staff. No box ticked in a group means everyone in that group.</p>
        {!d.population.department_ids?.length && !d.population.job_titles?.length && !d.population.pay_types?.length && !d.population.sources?.length && (
          <Alert tone="warning">No range is set, so this cycle takes <b>everyone</b> active or on leave in Staff ({c.preview?.counts.total ?? 0} people). Narrow it below if that is not intended.</Alert>
        )}
        <div className="grid gap-4 md:grid-cols-3">
          <Section title="Departments">
            <div className="max-h-56 space-y-1 overflow-auto rounded-lg border border-line p-2">
              {depts.data?.items.map((x) => (
                <div key={x.id}>
                  <Checkbox label={x.name} checked={!!d.population.department_ids?.includes(x.id)}
                    onChange={() => rules({ department_ids: toggle(d.population.department_ids, x.id) })} />
                </div>
              ))}
            </div>
          </Section>
          <Section title="Job titles">
            <div className="max-h-56 space-y-1 overflow-auto rounded-lg border border-line p-2">
              {titles.data?.items.map((x) => (
                <div key={x}>
                  <Checkbox label={x} checked={!!d.population.job_titles?.includes(x)}
                    onChange={() => rules({ job_titles: toggle(d.population.job_titles, x) })} />
                </div>
              ))}
            </div>
          </Section>
          <div className="space-y-4">
            <Section title="Pay type">
              {[['hourly', 'Hourly'], ['salaried', 'Salaried']].map(([k, l]) => (
                <div key={k}><Checkbox label={l} checked={!!d.population.pay_types?.includes(k)} onChange={() => rules({ pay_types: toggle(d.population.pay_types, k) })} /></div>
              ))}
            </Section>
            <Section title="Source">
              {[['adp', 'ADP'], ['non_adp', 'Non-ADP']].map(([k, l]) => (
                <div key={k}><Checkbox label={l} checked={!!d.population.sources?.includes(k)} onChange={() => rules({ sources: toggle(d.population.sources, k) })} /></div>
              ))}
            </Section>
            <Section title="Add one person">
              <EmployeePicker value={null} onChange={(e) => e && applyNow({ population: {
                ...d.population, include_ids: [...new Set([...(d.population.include_ids ?? []), e.id])],
                exclude_ids: (d.population.exclude_ids ?? []).filter((x) => x !== e.id) } })} />
            </Section>
          </div>
        </div>
      </Card>

      <Eligibility c={c} onExclude={(id) => applyNow({ population: {
        ...d.population, exclude_ids: [...new Set([...(d.population.exclude_ids ?? []), id])],
        include_ids: (d.population.include_ids ?? []).filter((x) => x !== id) } })}
        onForm={(id, form) => {
          const overrides = { ...d.form_overrides }
          if (form) overrides[id] = form; else delete overrides[id]
          applyNow({ form_overrides: overrides })
        }}
        overrides={d.form_overrides} excluded={d.population.exclude_ids ?? []}
        onRestore={(id) => applyNow({ population: { ...d.population, exclude_ids: (d.population.exclude_ids ?? []).filter((x) => x !== id) } })} />
    </div>
  )
}

type CandKey = 'name' | 'department' | 'form' | 'reviewer' | 'check'

function Eligibility({ c, overrides, excluded, onExclude, onForm, onRestore }: {
  c: CycleDetail; overrides: Record<string, string>; excluded: string[]
  onExclude: (id: string) => void; onForm: (id: string, form: string) => void; onRestore: (id: string) => void
}) {
  const [only, setOnly] = useState<'all' | 'blocked' | 'warnings'>('all')
  const p = c.preview
  const items = (p?.items ?? []).filter((x) => only === 'all' || (only === 'blocked' ? x.blocks.length : x.warnings.length))
  const { rows, sort, onSort } = useSortableRows<Candidate, CandKey>(items, {
    name: (x) => x.name, department: (x) => x.department, form: (x) => x.form, reviewer: (x) => x.reviewer,
    check: (x) => x.blocks.length * 10 + x.warnings.length,
  })
  if (!p) return null
  const k = p.counts
  return (
    <Card className="p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold text-fg">Eligibility check</h2>
        <span className="text-sm text-fg-secondary">
          {k.total} employees · {Object.entries(k.by_form).map(([f, n]) => `${FORM_LABEL[f] ?? f} ${n}`).join(' · ')} · in UniOps {k.in_system} · paper {k.paper}
          {k.entered_by_hr ? ` · entered by HR ${k.entered_by_hr}` : ''}
        </span>
      </div>
      {k.blocked > 0 && <Alert tone="danger" className="mb-3">{k.blocked} employee(s) block the launch: fix them on the Org Chart, or exclude them.</Alert>}
      <Toolbar className="mb-2">
        <Select value={only} onChange={(e) => setOnly(e.target.value as typeof only)}>
          <option value="all">Everyone</option>
          <option value="blocked">Blocking only ({k.blocked})</option>
          <option value="warnings">With warnings ({k.warnings})</option>
        </Select>
      </Toolbar>
      {rows.length === 0 ? <EmptyState size="compact" title="Nobody here." /> : (
        <TableScroll maxHeight="max-h-[32rem]">
          <Table density="compact">
            <THead>
              <Tr>
                <SortTh label="Employee" sortKey="name" sort={sort} onSort={onSort} />
                <SortTh label="Department" sortKey="department" sort={sort} onSort={onSort} />
                <SortTh label="Form" sortKey="form" sort={sort} onSort={onSort} />
                <SortTh label="Reviewer" sortKey="reviewer" sort={sort} onSort={onSort} />
                <SortTh label="Check" sortKey="check" sort={sort} onSort={onSort} />
                <Th />
              </Tr>
            </THead>
            <TBody>
              {rows.map((x) => (
                <Tr key={x.employee_id}>
                  <Td>
                    <div className="font-medium text-fg">{x.name}</div>
                    <div className="text-xs text-fg-muted">{x.employee_number} · {x.job_title ?? '—'}{x.paper ? ' · paper' : ''}</div>
                  </Td>
                  <Td>{x.department ?? '—'}</Td>
                  <Td>
                    <Select value={overrides[x.employee_id] ?? ''} onChange={(e) => onForm(x.employee_id, e.target.value)}>
                      <option value="">{FORM_LABEL[x.form] ?? x.form} (default)</option>
                      <option value="manager">Manager</option>
                      <option value="salaried">Salaried</option>
                    </Select>
                  </Td>
                  <Td>{x.reviewer ?? '—'}{x.reviewer && !x.reviewer_has_sign_in && <div className="text-xs text-fg-muted">no sign-in: HR enters</div>}</Td>
                  <Td>
                    {x.blocks.map((b, i) => <div key={`b${i}`} className="text-xs text-danger-fg">{b}</div>)}
                    {x.warnings.map((w, i) => <div key={`w${i}`} className="text-xs text-warning-fg">{w}</div>)}
                    {!x.blocks.length && !x.warnings.length && <Badge variant="success" size="sm">OK</Badge>}
                  </Td>
                  <Td align="right"><Button variant="link" className="text-xs" onClick={() => onExclude(x.employee_id)}>Exclude</Button></Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
      )}
      {excluded.length > 0 && (
        <p className="mt-3 text-xs text-fg-muted">
          {excluded.length} excluded by hand. <Button variant="link" className="text-xs" onClick={() => excluded.forEach(onRestore)}>Put them back</Button>
        </p>
      )}
    </Card>
  )
}

// ── Launched: dashboard and the review list (PR-TRK-01 / 02) ─────────────────

const STAGES: [string, string][] = [
  ['assessment', 'Assessment'], ['ready_to_share', 'Ready to share'], ['acknowledgement', 'Acknowledgement'],
  ['closed', 'Closed'], ['closed_incomplete', 'Closed — incomplete'], ['withdrawn', 'Withdrawn'],
]

function Running({ c }: { c: CycleDetail }) {
  const d = c.dashboard!
  const [filters, setFilters] = useState<Record<string, string | boolean | undefined>>({ cycle_id: c.id, status: '' })
  const set = (patch: Record<string, string | boolean | undefined>) => setFilters((f) => ({ ...f, ...patch }))
  return (
    <div className="space-y-6">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <Stat label="Complete" value={`${d.completion}%`} hint={`${d.done} of ${d.total - (d.stages.withdrawn ?? 0)}`} />
        <Stat label="Overdue" value={d.overdue} active={!!filters.overdue} onClick={() => set({ overdue: !filters.overdue })} />
        <Stat label="Paper waiting for a signed copy" value={d.paper_waiting}
          active={filters.stage === 'acknowledgement' && filters.paper === 'true'}
          onClick={() => set(filters.paper === 'true' ? { paper: undefined, stage: undefined } : { paper: 'true', stage: 'acknowledgement' })} />
        <Stat label="Entered by HR" value={d.entered_by_hr} />
        <Stat label="Reviews" value={d.total} />
      </div>
      <Card className="p-4">
        <h2 className="mb-3 text-sm font-semibold text-fg">By stage</h2>
        <div className="flex flex-wrap gap-2">
          {STAGES.filter(([k]) => d.stages[k]).map(([k, l]) => (
            <Button key={k} size="sm" variant={filters.stage === k ? 'primary' : 'secondary'}
              onClick={() => set({ stage: filters.stage === k ? undefined : k, status: k.startsWith('closed') || k === 'withdrawn' ? '' : filters.status })}>
              {l}: {d.stages[k]}
            </Button>
          ))}
        </div>
        <h2 className="mb-2 mt-5 text-sm font-semibold text-fg">By department</h2>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {d.by_department.map((x) => (
            <div key={x.department} className="rounded-lg border border-line p-2 text-sm">
              <div className="flex justify-between"><span>{x.department}</span><span className="font-medium">{x.completion}%</span></div>
              <div className="mt-1 h-1.5 rounded bg-surface-sunken"><div className="h-1.5 rounded bg-primary-600" style={{ width: `${x.completion}%` }} /></div>
              <div className="mt-1 text-xs text-fg-muted">{x.done} of {x.total} complete</div>
            </div>
          ))}
        </div>
      </Card>
      <HrReviewList filters={filters} set={set} />
    </div>
  )
}

type RowKey = 'employee' | 'department' | 'form' | 'reviewer' | 'status' | 'due' | 'overdue' | 'waiting'

function HrReviewList({ filters, set }: { filters: Record<string, string | boolean | undefined>; set: (p: Record<string, string | boolean | undefined>) => void }) {
  const navigate = useNavigate()
  const qs = reviewListQuery(filters)
  const { data, isLoading } = useHrReviews(qs)
  const depts = useDepartments()
  const exporter = useMutation({ mutationFn: () => cycleApi.exportReviews(qs) })
  const { rows, sort, onSort } = useSortableRows<HrReviewRow, RowKey>(data?.items, {
    employee: (r) => r.employee_name, department: (r) => r.department_name, form: (r) => r.form,
    reviewer: (r) => r.reviewer_name, status: (r) => r.stage_label ?? r.status, due: (r) => r.due_date,
    overdue: (r) => r.overdue_days, waiting: (r) => r.waiting_on,
  })
  return (
    <Section title="Reviews" actions={<Button variant="secondary" size="sm" disabled={exporter.isPending} onClick={() => exporter.mutate()}>
      <Download className="h-3.5 w-3.5" />Export</Button>}>
      <Toolbar>
        <SearchInput className="w-64" placeholder="Search employee or review number" value={String(filters.search ?? '')} onChange={(e) => set({ search: e.target.value })} />
        <Select value={String(filters.department_id ?? '')} onChange={(e) => set({ department_id: e.target.value || undefined })}>
          <option value="">All departments</option>
          {depts.data?.items.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </Select>
        <Select value={String(filters.form ?? '')} onChange={(e) => set({ form: e.target.value || undefined })}>
          <option value="">All forms</option>
          <option value="manager">Manager</option>
          <option value="salaried">Salaried</option>
        </Select>
        <Select value={String(filters.paper ?? '')} onChange={(e) => set({ paper: e.target.value || undefined })}>
          <option value="">In UniOps and paper</option>
          <option value="false">In UniOps</option>
          <option value="true">Paper</option>
        </Select>
        <Checkbox label="Overdue" checked={!!filters.overdue} onChange={(e) => set({ overdue: e.target.checked })} />
      </Toolbar>
      {exporter.error && <Alert tone="danger">{(exporter.error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : rows.length === 0 ? <EmptyState size="compact" title="No reviews match." /> : (
        <TableScroll>
          <Table>
            <THead>
              <Tr>
                <SortTh label="Employee" sortKey="employee" sort={sort} onSort={onSort} />
                <SortTh label="Department" sortKey="department" sort={sort} onSort={onSort} />
                <SortTh label="Form" sortKey="form" sort={sort} onSort={onSort} />
                <SortTh label="Reviewer" sortKey="reviewer" sort={sort} onSort={onSort} />
                <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} />
                <SortTh label="Waiting on" sortKey="waiting" sort={sort} onSort={onSort} />
                <SortTh label="Due" sortKey="due" sort={sort} onSort={onSort} />
                <SortTh label="Days overdue" sortKey="overdue" sort={sort} onSort={onSort} align="right" />
              </Tr>
            </THead>
            <TBody>
              {rows.map((r) => (
                <Tr key={r.id} interactive onClick={() => navigate(`/performance/reviews/${r.id}`)}>
                  <Td>
                    <div className="font-medium text-fg">{r.employee_name}</div>
                    <div className="text-xs text-fg-muted">{r.employee_number} · {r.number}{r.paper ? ' · paper' : ''}</div>
                  </Td>
                  <Td>{r.department_name ?? '—'}</Td>
                  <Td>{FORM_LABEL[r.form] ?? r.form}</Td>
                  <Td>{r.entered_by_hr ? `${r.reviewer_name ?? '—'} (HR enters)` : r.reviewer_name ?? '—'}</Td>
                  <Td><ReviewStatus row={r} /></Td>
                  <Td>{r.waiting_on ?? '—'}</Td>
                  <Td className="whitespace-nowrap">{r.due_date ? formatDate(r.due_date) : '—'}</Td>
                  <Td align="right" className={r.overdue_days ? 'font-medium text-danger-fg' : ''}>{r.overdue_days || '—'}</Td>
                </Tr>
              ))}
            </TBody>
          </Table>
        </TableScroll>
      )}
    </Section>
  )
}
