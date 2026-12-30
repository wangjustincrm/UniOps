import type { DocActionBody } from '@uniops/shell'
import { api, fetchAllPages } from '@/lib/api'
import type { WorkflowNodeDef, CurrentStep } from '@/types'
import type { ReminderResponse } from './reminder'

export type PrStatus =
  | 'draft'
  | 'submitted'
  | 'in_review'
  | 'approved'
  | 'returned'
  | 'rejected'
  | 'cancelled'

export type PrAction = 'submit' | 'approve' | 'return' | 'reject' | 'cancel' | 'recall'

export interface ApiPrLineItem {
  id: string
  description: string
  material_id?: string
  supplier_item_id?: string
  qty: number
  unit: string
  unit_price: number
  line_total: number
  notes?: string
}

export interface ApiPr {
  id: string
  number: string
  title: string
  type: number
  status: PrStatus
  currency: string
  amount: number
  vendor_id?: string
  vendor_name?: string
  is_prepaid: boolean
  cost_center_id?: string
  cost_center_name?: string
  department_id?: string | null
  department_name?: string
  budget_code?: string
  factor_combo?: Record<string, string> | null
  project_code?: string | null
  fixed_asset_id?: string | null
  required_by?: string
  service_completion_date?: string
  // Service/project receipt owner. owner_id is the raw column and is null on
  // every PR that never named one; owner_name always resolves — the server
  // falls back to the requester (epms-api app/crud/pr_owner.py), so the UI must
  // not re-implement that fallback.
  owner_id?: string | null
  owner_name?: string | null
  delivery_address?: string
  notes?: string
  over_budget: boolean
  over_budget_justification?: string | null
  submitted_at?: string
  approval_step_idx: number
  line_items: ApiPrLineItem[]
  po_id?: string
  po_number?: string
  // Returned by epms-api's PrResponse and always present; it was simply never
  // declared here. The Edit page needs the id (not just the name) to seed the
  // Owner picker when owner_id is NULL — i.e. when the owner IS the requester.
  created_by: string
  created_by_name?: string | null
  created_at: string
  updated_at: string
  current_step?: CurrentStep | null
}

export interface CreatePrBody {
  title: string
  type: number
  currency: string
  vendor_id?: string
  is_prepaid?: boolean
  project_code?: string
  fixed_asset_id?: string
  cost_center_id?: string
  department_id?: string
  budget_code?: string
  factor_combo?: Record<string, string>
  required_by?: string
  service_completion_date?: string
  // Omit to mean "the requester" — types 4/6 only collect it.
  owner_id?: string
  delivery_address?: string
  notes?: string
  over_budget_justification?: string
  // amount/vendor_name/line_total are recomputed server-side.
  line_items: Omit<ApiPrLineItem, 'id' | 'line_total'>[]
}

export interface UpdatePrBody {
  title?: string
  type?: number
  currency?: string
  vendor_id?: string
  // project_code was already being sent by the edit form's buildPayload() and
  // was simply missing here — an object built in a variable skips the excess
  // property check, so nothing complained.
  project_code?: string
  fixed_asset_id?: string
  cost_center_id?: string
  department_id?: string
  budget_code?: string
  factor_combo?: Record<string, string> | null
  required_by?: string
  service_completion_date?: string
  owner_id?: string
  delivery_address?: string
  notes?: string
  is_prepaid?: boolean
  over_budget_justification?: string
  // amount/vendor_name/line_total are recomputed server-side.
  line_items?: Omit<ApiPrLineItem, 'id' | 'line_total'>[]
}

// approve / return / reject carry expected_step, the step the decision is for —
// the server refuses it once the PR has moved past that step (ISS-0079).
export type PrActionBody = DocActionBody<PrAction>

export interface PrFilters {
  // Server-side column sort (GET … ?sort=<key>&dir=asc|desc); omitted = API default order.
  sort?: string
  dir?: 'asc' | 'desc'
  status?: PrStatus
  pr_type?: number
  department_id?: string
  is_prepaid?: boolean
  created_by?: string
  /** false = only PRs no PO has been raised from yet. */
  has_po?: boolean
  search?: string
  page?: number
  page_size?: number
}

export interface PrListResponse {
  items: ApiPr[]
  total: number
}

/** What an approval event really was (epms-api app/core/approval_event_kind.py).
 *  `skipped`: the engine skipped the step — stored as an "approve" by whoever
 *  triggered the skip, so the actor is NOT the approver (ISS-0077).
 *  `imported`: an approval backfilled by the PMS import account.
 *  `same_approver`: auto-approved for the person holding both steps (a real
 *  decision). `manual`: everything else. */
export type ApprovalEventKind = 'manual' | 'skipped' | 'imported' | 'same_approver'

export interface ApiEvent {
  id: string
  step_idx: number
  action: string
  actor_id: string
  actor_role: string
  actor_name?: string | null
  comment?: string | null
  created_at: string
  kind: ApprovalEventKind
  /** Why the step was skipped, marker stripped; set only when kind is skipped. */
  skip_reason?: string | null
  /** Rebuilt by the PMS history import (its actor was reconstructed), ISS-0273. */
  reconstructed?: boolean
}

export const prService = {
  list: (filters?: PrFilters) =>
    api.get<PrListResponse>('/pr', filters),

  listAll: (filters?: Omit<PrFilters, 'page' | 'page_size'>): Promise<PrListResponse> =>
    fetchAllPages((page, page_size) => prService.list({ ...filters, page, page_size })),

  /** Who raised the PRs the caller may see (the Requester filter, ISS-0387). */
  requesters: () =>
    api.get<{ id: string; full_name: string }[]>('/pr/requesters'),

  get: (id: string) =>
    api.get<ApiPr>(`/pr/${id}`),

  create: (body: CreatePrBody) =>
    api.post<ApiPr>('/pr', body),

  update: (id: string, body: UpdatePrBody) =>
    api.patch<ApiPr>(`/pr/${id}`, body),

  action: (id: string, body: PrActionBody) =>
    api.post<ApiPr>(`/pr/${id}/action`, body),

  events: (id: string) =>
    api.get<ApiEvent[]>(`/pr/${id}/events`),

  workflowSteps: (id: string) =>
    api.get<WorkflowNodeDef[]>(`/pr/${id}/workflow-steps`),

  /** Nudge whoever holds the open approval task (Approval Timeline button). */
  remind: (id: string) =>
    api.post<ReminderResponse>(`/pr/${id}/remind`),
}
