import { api } from '@/lib/api'

export type TaskType =
  | 'approve_pr'
  | 'approve_po'
  | 'approve_pa'
  | 'process_pa'
  | 'revise_pr'
  | 'revise_pa'
  | 'create_po'
  | 'place_order'
  | 'revise_po'
  | 'acknowledge_gr'
  | 'gr_damage_report'
  | 'collect_goods'
  | 'confirm_service_gr'
  | 'confirm_settlement'
  | 'review_match'
  | 'match_invoice'
  | 'resolve_exception'
  | 'attach_receipts'
  | 'create_pa'
  | 'create_prepayment_pa'
  | 'approve_budget_plan'
  | 'revise_budget_plan'
  | 'approve_agr'
  | 'revise_agr'
  | 'confirm_period'
  // PO sign-off (NC imports). document_type is 'posign', not 'po'.
  | 'sign_po'
  | 'revise_po_signoff'
  // Sales (sales-api, document_type 'sales'): sales_<event>, labelled in lib/taskTypes.ts.
  | `sales_${string}`

export interface ApiTask {
  id: string
  type: TaskType
  priority: 'urgent' | 'normal'
  document_type: string
  document_id: string
  document_number: string
  assigned_role: string
  // Set when the step went to one person; null = a role pool.
  assigned_user_id?: string | null
  title: string
  description?: string
  due_date?: string
  amount?: number
  // The document's currency (ISS-0315); null for non-EPMS documents = CAD.
  currency?: string | null
  vendor?: string
  is_completed: boolean
  created_at: string
  completed_at?: string
  // Who closed it; null = closed by the system when the document moved on.
  completed_by?: string | null
  completed_by_name?: string | null
}

export interface TaskFilters {
  type?: TaskType
  priority?: 'urgent' | 'normal'
  is_completed?: boolean
  document_type?: string
}

export interface TaskListResponse {
  items: ApiTask[]
  total: number
}

export const taskService = {
  list: (filters?: TaskFilters) =>
    api.get<TaskListResponse>('/tasks', filters),
  // No `complete()` wrapper on purpose: tasks are closed by the engine when the
  // underlying action is performed, never dismissed from the inbox. See the
  // note in TaskInboxPage's FullTaskCard.
}
