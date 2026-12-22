import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'

// ── Types (hr-api app/services/views.py) ─────────────────────────────────────

export interface ScaleLevel { value: number; label: string; description: string }
export interface FormItem { key: string; name: string; description: string }
export interface FormSection {
  key: string
  type: 'competencies' | 'kpis' | 'comment' | 'goals' | 'overall' | 'employee_comments'
  title: string
  prompt?: string
  group?: string
  items?: FormItem[]
  item_comment?: boolean
  required?: boolean
  text_section?: boolean
  mode?: 'pick' | 'calculated'
  weight?: number
  max_items?: number
}
export interface FormRound { key: string; label: string; weeks: number; text_required: boolean }
export interface FormDefinition {
  code: string
  name: string
  title: string
  intro: string
  scale: ScaleLevel[]
  rounds?: FormRound[]
  sections: FormSection[]
  signatures: string[]
  acknowledgement: string
  footer: string
}

export interface Answers {
  ratings?: Record<string, number>
  item_comments?: Record<string, string>
  comments?: Record<string, string>
  overall?: number | null
}

export type Stage = 'waiting' | 'assessment' | 'ready_to_share' | 'acknowledgement' | 'closed' | 'withdrawn'

export interface RoundSummary { seq: number; label: string; due_date: string; stage: Stage; closed_how: string | null }

export interface ReviewRow {
  id: string
  number: string
  type: string
  reason: string | null
  employee_id: string
  employee_number: string
  employee_name: string
  job_title: string | null
  department_name: string | null
  reviewer_name: string | null
  entered_by_hr: boolean
  start_date: string
  status: 'open' | 'awaiting_hr' | 'closed' | 'withdrawn' | 'closed_incomplete'
  outcome: string | null
  current_round: string | null
  stage: Stage | null
  stage_label: string | null
  due_date: string | null
  waiting_on: string | null
  rounds: RoundSummary[]
  cycle_id: string | null
  period_end: string | null
}

export interface RoundDetail {
  seq: number
  key: string | null
  label: string
  due_date: string
  stage: Stage
  stage_label: string
  closed_how: string | null
  meeting_date: string | null
  shared_at: string | null
  ack_mode: 'system' | 'paper' | null
  acknowledged_at: string | null
  signed_on: string | null
  refused: boolean
  witness: string | null
  submitted_at: string | null
  employee_comments: string | null
  disagree: boolean
  answers: Answers | null
  /** PR-RES-09: HR may close it as not acknowledged after this day (reviewer, manager, HR only). */
  not_acknowledged_after: string | null
  overall_label?: string | null
  missing?: string[]
}

export interface ReviewDetail extends Omit<ReviewRow, 'rounds'> {
  form: FormDefinition
  hire_date: string | null
  reviewer_title: string | null
  outcome_note: string | null
  extended_to: string | null
  withdrawn_reason: string | null
  my_roles: string[]
  can_assess: boolean
  /** Whether the employee's history (PR-TRK-08) is open to me. */
  can_view_history: boolean
  /** HR only: a step waits on a reviewer whose sign-in is inactive (PR-ORG-06). */
  reviewer_inactive?: boolean
  rounds: RoundDetail[]
  notes: { id: string; author: string; shared: boolean; body: string; created_at: string }[]
  files: { id: string; round_seq: number; file_name: string; size: number; uploaded_at: string }[]
  events: { action: string; round_seq: number | null; actor: string | null; detail: Record<string, unknown>; at: string }[]
  /** PR-CYC-07: on an annual review, the same year's semi-annual one, read-only. */
  semi_annual: { id: string; number: string; status: string; form: FormDefinition; rounds: RoundDetail[] } | null
}

export interface Me { user_id: string; name: string; is_hr: boolean; employee_number: string | null; has_grants: boolean }
export interface EmployeeHit { id: string; employee_number: string; name: string; job_title: string | null; department: string | null; hire_date: string | null }
export interface PersonPreview { employee_id: string | null; name: string; title: string | null; has_sign_in: boolean }
export interface ReviewerPreview { reviewer: PersonPreview | null; dept_manager: PersonPreview | null; problem: string | null; hire_date: string | null }
export interface FormVersion { id: string; code: string; version: number; definition: FormDefinition; created_at: string }

// ── Labels ───────────────────────────────────────────────────────────────────

export const REASON_LABEL: Record<string, string> = { new_hire: 'New hire', transfer: 'Transfer', promotion: 'Promotion' }
export const OUTCOME_LABEL: Record<string, string> = { confirm: 'Confirmed', extend: 'Extended', not_confirmed: 'Not confirmed' }
export const STATUS_LABEL: Record<string, string> = {
  open: 'Open', awaiting_hr: 'Waiting for HR', closed: 'Closed', withdrawn: 'Withdrawn',
  closed_incomplete: 'Closed — incomplete',
}
export const CLOSED_HOW_LABEL: Record<string, string> = {
  acknowledged: 'Acknowledged in UniOps', paper: 'Signed on paper', refused: 'Refused to sign', withdrawn: 'Withdrawn',
  not_acknowledged: 'Closed — not acknowledged', incomplete: 'Closed — incomplete',
}
export const EVENT_LABEL: Record<string, string> = {
  started: 'Review started', submitted: 'Assessment submitted', shared: 'Shared with the employee',
  printed_for_signature: 'Printed for signature', acknowledged: 'Acknowledged by the employee',
  signed_copy_uploaded: 'Signed copy uploaded', refused_to_sign: 'Employee refused to sign',
  outcome_recorded: 'Outcome recorded', outcome_approved: 'Outcome approved by HR', outcome_returned: 'Outcome returned by HR',
  withdrawn: 'Withdrawn', reviewer_changed: 'Reviewer changed', note_added: 'Note added', viewed: 'Viewed',
  printed: 'Printed', file_downloaded: 'Signed copy downloaded',
  closed_not_acknowledged: 'Closed — not acknowledged', closed_incomplete: 'Closed — incomplete (cycle closed)',
  due_dates_changed: 'Due dates changed', exported: 'Exported',
  history_viewed: 'Employee history viewed', reminder_sent: 'Reminder sent',
}

// ── Queries ──────────────────────────────────────────────────────────────────

const P = '/performance'

export const useMe = () => useQuery<Me>({ queryKey: ['hr-me'], queryFn: () => api.get(`${P}/me`), staleTime: 60_000 })
export const useTodo = () => useQuery<{ items: ReviewRow[] }>({ queryKey: ['perf', 'todo'], queryFn: () => api.get(`${P}/todo`) })
export const useMine = () => useQuery<{ items: ReviewRow[] }>({ queryKey: ['perf', 'mine'], queryFn: () => api.get(`${P}/mine`) })
export const useTeam = () => useQuery<{ items: (ReviewRow & { as_reviewer: boolean; as_dept_manager: boolean; overdue: boolean })[] }>({ queryKey: ['perf', 'team'], queryFn: () => api.get(`${P}/team`) })
export const useProbation = (status: string, search: string) => useQuery<{ items: ReviewRow[] }>({
  queryKey: ['perf', 'probation', status, search],
  queryFn: () => api.get(`${P}/probation?${new URLSearchParams({ status, ...(search ? { search } : {}) })}`),
  placeholderData: (prev) => prev,
})
export const useReview = (id: string | undefined) => useQuery<ReviewDetail>({
  queryKey: ['perf', 'review', id], queryFn: () => api.get(`${P}/reviews/${id}`), enabled: !!id,
})
export const useForms = () => useQuery<{ items: FormVersion[] }>({ queryKey: ['perf', 'forms'], queryFn: () => api.get(`${P}/forms`) })
export const useSettings = () => useQuery<{ no_review_titles?: string[] }>({ queryKey: ['perf', 'settings'], queryFn: () => api.get(`${P}/settings`) })

export function searchEmployees(search: string) {
  return api.get<{ items: EmployeeHit[] }>(`${P}/employees?${new URLSearchParams({ search })}`)
}
export function previewReviewer(employeeId: string) {
  return api.get<ReviewerPreview>(`${P}/employees/${employeeId}/reviewer`)
}

/** Every write: one mutation, the review refetched afterwards. */
export function useReviewAction() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSettled: () => qc.invalidateQueries({ queryKey: ['perf'] }),
  })
}

export const perfApi = {
  start: (body: { employee_id: string; start_date: string; reason: string; reviewer_employee_id?: string | null }) =>
    api.post<{ id: string; number: string }>(`${P}/reviews/probation`, body),
  saveAnswers: (id: string, seq: number, answers: Answers) =>
    api.put<{ missing: string[] }>(`${P}/reviews/${id}/rounds/${seq}/answers`, { answers }),
  submit: (id: string, seq: number) => api.post(`${P}/reviews/${id}/rounds/${seq}/submit`),
  share: (id: string, seq: number, meeting_date: string, mode: 'system' | 'paper') =>
    api.post(`${P}/reviews/${id}/rounds/${seq}/share`, { meeting_date, mode }),
  acknowledge: (id: string, seq: number, comments: string, disagree: boolean) =>
    api.post(`${P}/reviews/${id}/rounds/${seq}/acknowledge`, { comments, disagree }),
  paper: (id: string, seq: number, form: FormData) => api.form(`${P}/reviews/${id}/rounds/${seq}/paper`, form),
  outcome: (id: string, outcome: string, note: string, extended_to: string | null) =>
    api.post(`${P}/reviews/${id}/outcome`, { outcome, note, extended_to }),
  decide: (id: string, approve: boolean, note: string) => api.post(`${P}/reviews/${id}/outcome/decision`, { approve, note }),
  withdraw: (id: string, reason: string) => api.post(`${P}/reviews/${id}/withdraw`, { reason }),
  reassign: (id: string, reviewer_employee_id: string, reason: string) =>
    api.post(`${P}/reviews/${id}/reviewer`, { reviewer_employee_id, reason }),
  note: (id: string, body: string, shared: boolean) => api.post(`${P}/reviews/${id}/notes`, { body, shared }),
  pdf: (id: string, blank = false) => api.open(`${P}/reviews/${id}/pdf${blank ? '?blank=true' : ''}`),
  file: (id: string, fileId: string) => api.open(`${P}/reviews/${id}/files/${fileId}`),
  formPreview: (code: string) => api.open(`${P}/forms/${code}/preview.pdf`),
  editForm: (code: string, edits: unknown) => api.put<{ version: number; changed: boolean }>(`${P}/forms/${code}`, edits),
  saveSettings: (no_review_titles: string[]) => api.put(`${P}/settings`, { no_review_titles }),
}

// ── Cycles (slice 2) ─────────────────────────────────────────────────────────

export const CYCLE_TYPE_LABEL: Record<string, string> = { semi_annual: 'Semi-annual', annual: 'Annual', ad_hoc: 'Ad hoc' }
export const CYCLE_STATUS_LABEL: Record<string, string> = { draft: 'Draft', launched: 'Launched', closed: 'Closed', cancelled: 'Cancelled' }
export const FORM_LABEL: Record<string, string> = { manager: 'Manager', salaried: 'Salaried', weighted: 'Weighted', probation: 'Probation' }

export interface PopulationRules {
  department_ids?: string[]
  pay_types?: string[]
  sources?: string[]
  job_titles?: string[]
  include_ids?: string[]
  exclude_ids?: string[]
}

export interface CycleBase {
  id: string
  name: string
  type: 'semi_annual' | 'annual' | 'ad_hoc'
  status: 'draft' | 'launched' | 'closed' | 'cancelled'
  period_start: string
  period_end: string
  assessment_due: string
  share_due: string
  ack_due: string
  population: PopulationRules
  form_overrides: Record<string, string>
  launched_at: string | null
  closed_at: string | null
  status_reason: string | null
}
export interface CycleRow extends CycleBase { reviews?: number; completion?: number; overdue?: number }

export interface Candidate {
  employee_id: string
  employee_number: string
  name: string
  job_title: string | null
  department: string | null
  status: string
  pay_type: string | null
  is_manager: boolean
  form: string
  reviewer: string | null
  reviewer_has_sign_in: boolean
  paper: boolean
  blocks: string[]
  warnings: string[]
}

export interface Dashboard {
  total: number
  stages: Record<string, number>
  overdue: number
  paper_waiting: number
  entered_by_hr: number
  done: number
  completion: number
  by_department: { department: string; total: number; done: number; completion: number }[]
}

export interface CycleDetail extends CycleBase {
  preview?: { items: Candidate[]; counts: { total: number; by_form: Record<string, number>; in_system: number; paper: number; entered_by_hr: number; blocked: number; warnings: number } }
  dashboard?: Dashboard
}

export interface HrReviewRow extends ReviewRow { form: string; overdue_days: number; paper: boolean; last_activity: string; reviewer_inactive: boolean }

export type CycleInput = Pick<CycleBase, 'name' | 'type' | 'period_start' | 'period_end' | 'assessment_due' | 'share_due' | 'ack_due' | 'population' | 'form_overrides'>

export const useCycles = () => useQuery<{ items: CycleRow[] }>({ queryKey: ['perf', 'cycles'], queryFn: () => api.get(`${P}/cycles`) })
export const useCycle = (id: string | undefined) => useQuery<CycleDetail>({
  queryKey: ['perf', 'cycle', id], queryFn: () => api.get(`${P}/cycles/${id}`), enabled: !!id,
})
export const useDepartments = () => useQuery<{ items: { id: string; name: string }[] }>({
  queryKey: ['perf', 'departments'], queryFn: () => api.get(`${P}/departments`), staleTime: 300_000,
})
export const useJobTitles = () => useQuery<{ items: string[] }>({
  queryKey: ['perf', 'job-titles'], queryFn: () => api.get(`${P}/job-titles`), staleTime: 300_000,
})

export function reviewListQuery(filters: Record<string, string | boolean | undefined>): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(filters)) {
    if (v === undefined || v === '' || v === false) continue
    q.set(k, String(v))
  }
  if (!('status' in filters)) q.set('status', 'active')
  return q.toString()
}
export const useHrReviews = (qs: string) => useQuery<{ items: HrReviewRow[] }>({
  queryKey: ['perf', 'hr-reviews', qs], queryFn: () => api.get(`${P}/reviews?${qs}`), placeholderData: (prev) => prev,
})

export const cycleApi = {
  create: (body: CycleInput) => api.post<{ id: string }>(`${P}/cycles`, body),
  update: (id: string, body: CycleInput) => api.put(`${P}/cycles/${id}`, body),
  launch: (id: string) => api.post<{ reviews: number }>(`${P}/cycles/${id}/launch`),
  copy: (id: string) => api.post<{ id: string }>(`${P}/cycles/${id}/copy`),
  addEmployee: (id: string, employee_id: string, form: string | null) =>
    api.post(`${P}/cycles/${id}/employees`, { employee_id, form }),
  extend: (id: string, body: { assessment_due?: string; share_due?: string; ack_due?: string }) =>
    api.post(`${P}/cycles/${id}/extend`, body),
  close: (id: string, force: boolean, reason: string) => api.post<{ closed_incomplete: number }>(`${P}/cycles/${id}/close`, { force, reason }),
  cancel: (id: string, reason: string) => api.post(`${P}/cycles/${id}/cancel`, { reason }),
  exportReviews: (qs: string) => api.open(`${P}/reviews-export?${qs}`),
  notAcknowledged: (reviewId: string, seq: number, note: string) =>
    api.post(`${P}/reviews/${reviewId}/rounds/${seq}/not-acknowledged`, { note }),
}


// ── Slice 3: viewer grants, overdue and reminders, employee history ──────────

export interface Grant {
  id: string
  grantee_user_id: string
  grantee_name: string
  department_ids: string[]
  employee_ids: string[]
  ends_on: string | null
  note: string | null
  granted_by_name: string
  created_at: string
  revoked_at: string | null
  revoked_by_name: string | null
  active: boolean
}
export interface UserHit { id: string; name: string; email: string }
export interface HistoryRow extends ReviewRow { result: { label: string | null; score: number | null; checkpoint: string | null } | null }
export interface History {
  employee: { id: string; name: string; employee_number: string; job_title: string | null; hire_date: string | null; status: string }
  items: HistoryRow[]
}

export const useGrants = () => useQuery<{ items: Grant[] }>({ queryKey: ['perf', 'grants'], queryFn: () => api.get(`${P}/grants`) })
export const useShared = () => useQuery<{ items: ReviewRow[]; has_grants: boolean }>({ queryKey: ['perf', 'shared'], queryFn: () => api.get(`${P}/shared`) })
export const useOverdue = () => useQuery<{ items: HrReviewRow[]; no_manager: { department: string; reviews: number }[] }>({ queryKey: ['perf', 'overdue'], queryFn: () => api.get(`${P}/overdue`) })
export const useHistory = (employeeId: string | undefined) => useQuery<History>({
  queryKey: ['perf', 'history', employeeId], queryFn: () => api.get(`${P}/employees/${employeeId}/history`), enabled: !!employeeId,
})
export function searchUsers(search: string) {
  return api.get<{ items: UserHit[] }>(`${P}/users?${new URLSearchParams({ search })}`)
}
export const oversightApi = {
  grant: (body: { grantee_user_id: string; department_ids: string[]; employee_ids: string[]; ends_on: string | null; note: string | null }) =>
    api.post<{ id: string }>(`${P}/grants`, body),
  revoke: (id: string) => api.post(`${P}/grants/${id}/revoke`),
  remind: (review_ids: string[]) => api.post<{ tasks: number; reviews: number }>(`${P}/remind`, { review_ids }),
}
