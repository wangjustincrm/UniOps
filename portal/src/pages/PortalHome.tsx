import { useState, useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  UserCheck,
  ArrowRight, CheckCircle2, AlertCircle,
  Briefcase, CreditCard, Activity, Cloud, ChevronDown, ChevronRight, Store, UsersRound,
} from 'lucide-react'
import { useAuthStore } from '@/store/auth'
import { epmsApi, oaApi, EPMS_URL, OA_URL, VMS_URL, FINANCE_URL, BOOKING_URL, INVENTORY_URL, SALES_URL, HR_URL, encodeSession } from '@/lib/api'
import { cn, timeAgo } from '@/lib/utils'
import { groupTasks } from '@/lib/groupTasks'
import { usePortalSidebarCollapsed } from '@/lib/sidebarCollapsed'
import { MODULE, type ModuleKey } from '@/lib/modules'
import { useRolePermissions } from '@/hooks/useRolePermissions'
import { PortalSidebar } from '@/components/layout/PortalSidebar'
import { TopHeader } from '@/components/layout/TopHeader'
import { FINANCE_ACCESS_PERMS, BOOKING_ACCESS_PERMS, SALES_ACCESS_PERMS, MRP_URL } from '@/components/layout/navConfig'

import { Button, Badge, Card, cardClass, formatMoney } from '@uniops/shell'
// ── Config ────────────────────────────────────────────────────────────────────

const EPMS_API = (import.meta.env.VITE_EPMS_API_URL as string | undefined) || 'http://localhost:8000'
const OA_API   = (import.meta.env.VITE_OA_API_URL   as string | undefined) || 'http://localhost:8006'

// ── Types ─────────────────────────────────────────────────────────────────────

interface EpmsTask {
  id: string
  type: string
  priority: string
  document_type: string
  document_id: string
  document_number: string
  title: string
  amount: number | null
  // The document's currency (ISS-0315); null for non-EPMS documents.
  currency?: string | null
  vendor: string | null
  description?: string | null
  created_at: string
}

// Task types whose stored description is what the person needs to act: where
// to collect the goods (PRD 3.13.4, ISS-0400). Same list as the EPMS Task Inbox
// (epms/src/lib/taskTypes.ts DESCRIPTION_IN_CARD).
const EPMS_DESCRIPTION_IN_ROW = new Set(['collect_goods'])

interface OaTask {
  id: string
  claim_number: string
  claim_type: string
  employee_name: string
  net_amount: number
  currency: string
  status: string
  submitted_at: string | null
  created_at: string
}

interface UnifiedTask {
  id: string
  module: 'EPMS' | 'EXPENSE' | 'SALES' | 'VMS' | 'HR'
  title: string
  docNumber: string
  /** Identity used to merge the same task echoed across feeds. Defaults to
   *  docNumber, but doc types with non-unique numbers (e.g. budget plans, whose
   *  number is the synthetic "BP-FY2026" shared by every cost center) must key on
   *  the document id instead so distinct rows don't collapse into one. */
  dedupKey: string
  amount: number | null
  currency: string
  urgent: boolean
  href: string
  createdAt: string
  /** Task-type bucket key within a module (raw type / status / doc_type). */
  groupKey: string
  /** Human label for the group header. */
  groupLabel: string
  /** A line under the title (e.g. where to collect the goods). */
  note?: string | null
}

// ── Hooks ─────────────────────────────────────────────────────────────────────

function useHealthCheck(apiBase: string, path: string, key: string) {
  return useQuery<{ ok: boolean; latencyMs: number }>({
    queryKey: [key, 'health-v2'],
    queryFn: async () => {
      const t0 = performance.now()
      const res = await fetch(`${apiBase}${path}`).catch(() => null)
      return { ok: !!res?.ok, latencyMs: Math.round(performance.now() - t0) }
    },
    retry: 0,
    staleTime: 30_000,
    refetchInterval: 60_000,
  })
}

function useEpmsTasks() {
  return useQuery<{ items: EpmsTask[]; total: number }>({
    queryKey: ['portal-epms-tasks'],
    queryFn: () => epmsApi.get<{ items: EpmsTask[]; total: number }>('/tasks?is_completed=false'),
    staleTime: 60_000,
    retry: 1,
  })
}

function useOaTasks() {
  return useQuery<{ items: OaTask[]; total: number }>({
    queryKey: ['portal-oa-tasks'],
    queryFn: () => oaApi.get<{ items: OaTask[]; total: number }>('/api/v1/expenses/my-actions'),
    staleTime: 60_000,
    retry: 1,
  })
}

// OA rows that reach the inbox only through the EPMS feed carry no claim
// status; INB-002 groups OA rows by status, so ask OA for it (ISS-0220).
function useOaClaimStatuses(epmsItems: EpmsTask[] | undefined) {
  const ids = useMemo(
    () => [...new Set((epmsItems ?? [])
      .filter((t) => oaPathFor(t.document_type))
      .map((t) => t.document_id))].sort(),
    [epmsItems],
  )
  return useQuery<Record<string, string>>({
    queryKey: ['portal-oa-claim-statuses', ids],
    queryFn: async () => {
      const rows = await oaApi.post<{ id: string; status: string }[]>(
        '/api/v1/expenses/statuses', { ids })
      return Object.fromEntries(rows.map((r) => [r.id, r.status]))
    },
    enabled: ids.length > 0,
    staleTime: 60_000,
    retry: 1,
  })
}

// ── Helpers ───────────────────────────────────────────────────────────────────

function buildSession(auth: ReturnType<typeof useAuthStore.getState>): string {
  if (!auth.token || !auth.user) return ''
  return encodeSession(auth.token, auth.refreshToken ?? '', auth.user)
}

const DOC_PATH: Record<string, string> = {
  pr: '/pr', po: '/po', pa: '/pa', gr: '/gr', invoice: '/invoices', agr: '/agreements',
  // budget_plan is handled separately — it deep-links into the Finance module
  // (see the budget_plan branch in the task mapper), not EPMS.
  // VMS doc types deep-link into the VMS frontend, not EPMS.
  // VMS_DEEPLINK below picks the right per-doc-type path.
  vms_visit: '/',
  vms_train: '/visitor',
  vms_ppe:   '/visitor',
  // PO sign-off tasks carry document_type 'posign' and anchor on the PO.
  // Without this the fallback below deep-links to /dashboard/<uuid>, which is
  // not a page.
  posign: '/po',
}

// Tasks whose document_type belongs to VMS (deep-linked to VMS_URL, not EPMS_URL).
const VMS_DOC_TYPES = new Set(['vms_visit', 'vms_train', 'vms_ppe'])

// OA-owned doc types. Expense claims and Direct PAs reach approvers via approval-api
// and therefore surface in the EPMS task feed too — but they must deep-link into OA,
// not EPMS. Expense claims → /expenses/:id, Direct PAs → /pa/:id.
// NOTE: only "pa_dir" (Direct PA) is OA-owned. "pa" is a PO-based PA owned by EPMS
// (it has an EPMS PaDetailPage), so it must NOT be routed/labelled as OA/Expense.
function oaPathFor(docType: string): string | null {
  const dt = docType.toLowerCase()
  if (['exp', 'mil', 'trv', 'cfm'].includes(dt) || dt.startsWith('cfm')) return '/expenses'
  if (dt === 'tra') return '/travel'
  // 'pa_dir' deliberately absent: OA's Direct PA is retired and its /pa routes
  // are gone, so a link there would land on the shell's "No route matched".
  // Returning null leaves the row unlinked rather than sending someone nowhere.
  return null
}

// Per-doc-type deeplink path under VMS_URL. document_id is the visit ID for
// vms_visit and the visitor ID for vms_train / vms_ppe.
function vmsDeeplinkPath(docType: string, docId: string): string {
  if (docType === 'vms_train' || docType === 'vms_ppe') {
    return `/visitor/${docId}/compliance`
  }
  return `/${docId}`
}

const CLAIM_TYPE_LABEL: Record<string, string> = {
  EXP: 'Expense Claim', MIL: 'Mileage Claim', TRV: 'Travel Expense',
  // TRA rows started arriving on the OA feed once /expenses/my-actions became
  // task-driven (they have approval tasks like any other claim; the old
  // workflow-step query only looked at exp/mil/trv/cfm). Without a label the
  // row title read "TRA — Pending Dept. Approval".
  TRA: 'Travel Application',
}

// OA tasks that reach the inbox only through the EPMS feed (approval-api writes
// approve_<code> / revise_<code> / process_expense into the shared tasks
// table). OA's own feed (my-actions) lists only what the caller can act on, so
// e.g. a System Administrator — who sees every task in the EPMS feed — gets
// these rows without a claim status to group by. Name them in full rather
// than humanize()'s "Approve Tra" (ISS-0220).
const OA_DOC_LABEL: Record<string, string> = {
  exp: 'General Expense', mil: 'Mileage', trv: 'Travel Expense',
  tra: 'Travel Application', cfm: 'Custom Form',
}

function oaTaskLabel(type: string, docType: string): string {
  const dt = docType.toLowerCase()
  const doc = OA_DOC_LABEL[dt] ?? (dt.startsWith('cfm') ? OA_DOC_LABEL.cfm : null)
  if (type === 'process_expense') return 'Record Expense Payment'
  if (doc && type.startsWith('approve_')) return `Approve ${doc}`
  if (doc && type.startsWith('revise_')) return `Revise ${doc}`
  return humanize(type)
}

const STATUS_LABEL: Record<string, string> = {
  submitted: 'Pending Dept. Approval',
  in_review: 'Pending Finance Review',
  approved:  'Approved — Awaiting Payment',
  pending_approval: 'Pending Visit Approval',  // shared by VMS
}

// ── Module card ───────────────────────────────────────────────────────────────

/** Words and icon of a module card come from the module registry (also used by the sign-in page). */
function moduleCard(key: ModuleKey) {
  const m = MODULE[key]
  const Icon = m.icon
  return { icon: <Icon className="h-5 w-5 text-primary-600" />, iconBg: 'bg-primary-50', label: m.label, description: m.description }
}

interface ModuleCardProps {
  icon: React.ReactNode
  iconBg: string
  label: string
  description: string
  href: string
  healthy: boolean | undefined
  loading: boolean
  comingSoon?: boolean
}

function ModuleCard({ icon, iconBg, label, description, href, healthy, loading, comingSoon = false }: ModuleCardProps) {
  const isDown = !comingSoon && !loading && healthy === false
  const statusLabel = comingSoon ? 'Coming Soon' : isDown ? 'Offline' : 'Active'
  const statusTone = comingSoon ? 'neutral' : isDown ? 'danger' : 'success'

  const inner = (
    <div className={cn(
      cn(cardClass(), 'flex h-full flex-col p-5 transition-all duration-150'),
      comingSoon
        ? 'opacity-50 cursor-not-allowed border-line'
        : isDown
          ? 'opacity-60 cursor-not-allowed border-line'
          : 'cursor-pointer border-line hover:border-primary-400 hover:shadow-teal-md group',
    )}>
      <div className="flex items-start justify-between mb-4">
        <div className={cn('flex h-10 w-10 items-center justify-center rounded-lg', iconBg)}>
          {icon}
        </div>
        <Badge size="sm" variant={statusTone}>
          {statusLabel}
        </Badge>
      </div>
      <p className="text-sm font-semibold text-fg">{label}</p>
      <p className="mt-1 text-xs text-fg-muted leading-relaxed">{description}</p>
      {!comingSoon && (
        <div className={cn(
          'mt-auto pt-4 flex items-center gap-1 text-xs font-medium transition-colors',
          isDown ? 'text-fg-faint' : 'text-primary-600 group-hover:text-primary-700',
        )}>
          Explore Module <ArrowRight className="h-3.5 w-3.5" />
        </div>
      )}
    </div>
  )

  return comingSoon || isDown
    ? <div className="h-full">{inner}</div>
    : <a href={href} className="block h-full">{inner}</a>
}

// ── Task row ──────────────────────────────────────────────────────────────────

const MODULE_STYLE: Record<string, { border: string; badge: string; label: string }> = {
  EPMS:    { border: 'border-l-primary-500',  badge: 'text-primary-600',  label: 'EPMS' },
  EXPENSE: { border: 'border-l-warning-400',    badge: 'text-warning-fg',    label: 'Expense' },
  VMS:     { border: 'border-l-success-solid',  badge: 'text-success-fg',  label: 'Visitor' },
  SALES:   { border: 'border-l-sky-500',      badge: 'text-sky-600',      label: 'Sales' },
  HR:      { border: 'border-l-info-solid',     badge: 'text-info-fg',     label: 'HR' },
}

const MODULE_ORDER: UnifiedTask['module'][] = ['EPMS', 'EXPENSE', 'VMS', 'SALES', 'HR']

const MODULE_HEADING: Record<UnifiedTask['module'], string> = {
  EPMS: 'EPMS', EXPENSE: 'Expense', VMS: 'Visitor', HR: 'HR',
  SALES: 'Sales',
}

// EPMS engine task types → display labels (inlined; portal has no taskTypes.ts).
// Names as in EPMS.md 3.7.1, one for every type the EPMS Task Inbox knows (ISS-0405).
const EPMS_TYPE_LABELS: Record<string, string> = {
  // Sales (sales-api, document_type 'sales'; sales-api app/domain/notifications.py),
  // shown under the Sales heading.
  sales_unreadable_file: 'Unreadable inbound file',
  sales_sftp_fetch_failed: 'SFTP fetch failed',
  sales_sftp_auth_failed: 'SFTP authentication failed',
  sales_file_not_stored: 'Inbound file not stored',
  sales_shopify_fetch_failed: 'Shopify fetch failed',
  sales_shopify_auth_failed: 'Shopify authentication failed',
  sales_amazon_fetch_failed: 'Amazon fetch failed',
  sales_amazon_auth_failed: 'Amazon authentication failed',
  sales_order_file_bad: 'Order file could not be read',
  sales_order_review: 'Order needs review (unmapped item, unit, partner, DC, address)',
  sales_order_archived: 'Paid order archived in Shopify before its 940',
  sales_changed_after_940: 'Order changed after its 940',
  sales_940_failed: '940 failed',
  sales_940_rejected: '940 rejected by the warehouse (997)',
  sales_940_timeout: 'No 997 for a 940 (ACK timeout)',
  sales_997_unmatched: '997 matches no file',
  sales_send_refused: 'A send was refused by the write guard',
  sales_945_validation: '945 validation check',
  sales_short_shipment: 'Short shipment',
  sales_second_945: 'A second, different 945',
  sales_945_no_order: '945 with no order',
  sales_945_line: '945 line matches no order line',
  sales_shopify_write: 'Shopify write-back failed',
  sales_invoice_hold: 'Invoice on hold',
  sales_invoice_failed: 'Invoice not sent',
  sales_order_return: 'Return or cancellation after shipment',
  sales_cancel_after_940: 'Cancelled at source after the 940',
  sales_transfer_failed: 'Transfer 943 failed',
  sales_943_rejected: '943 rejected by the warehouse (997)',
  sales_943_timeout: 'No 997 for a 943 (ACK timeout)',
  sales_transfer_discrepancy: 'Transfer discrepancy',
  sales_partial_receipt: 'Transfer partially received',
  sales_second_944: 'A second, different 944',
  sales_944_no_transfer: '944 with no transfer',
  sales_partner_no_abbrev: 'Partner without an abbreviation',
  sales_test: 'Test notification',
  create_pr: 'Create Purchase Request',
  create_po: 'Create Purchase Order',
  create_pa: 'Create Payment Application',
  create_prepayment_pa: 'Create Prepayment PA',
  approve_pr: 'Approve Purchase Request',
  approve_po: 'Approve Purchase Order',
  approve_pa: 'Approve Payment Application',
  sign_po: 'Sign Purchase Order',
  place_order: 'Place Order',
  confirm_settlement: 'Confirm Settlement',
  review_match: 'Confirm Invoice Match',
  match_invoice: 'Match Invoice to PO',
  resolve_exception: 'Resolve Match Exception',
  attach_receipts: 'Attach Invoice Receipts',
  chase_agreement_invoice: 'Chase Missing Invoice',
  process_pa: 'Process Payment Application',
  approve_agr: 'Approve Agreement',
  revise_agr: 'Revise Agreement',
  revise_pr: 'Revise Purchase Request',
  revise_po: 'Revise Purchase Order',
  revise_po_signoff: 'Revise PO Sign-off',
  revise_pa: 'Revise Payment Application',
  acknowledge_gr: 'Acknowledge Goods Receipt',
  collect_goods: 'Collect Goods',
  confirm_service_gr: 'Confirm Service Receipt',
  confirm_receipt: 'Confirm Goods Receipt',
  confirm_period: 'Confirm Service Period',
  gr_damage_report: 'Report Goods Damage',
  approve_budget_plan: 'Approve Budget Plan',
  revise_budget_plan: 'Revise Budget Plan',
  // Raised by the NC purchase sync for what it could not import (epms-api
  // services/nc_purchase_sync/error_tasks.py); system_admin only.
  import_erp_vendor: 'Import ERP Vendor',
  resolve_nc_sync_error: 'Resolve NC Sync Error',
  // mdm-api services/nc_readback.py: one standing task for the whole NC To-do list.
  resolve_nc_person_todos: 'NC Person Updates',
  // HR module, Performance Review (hr-api).
  complete_hr_review: 'Complete Performance Review',
  share_hr_review: 'Share Performance Review',
  acknowledge_hr_review: 'Acknowledge Your Review',
  upload_signed_hr_review: 'Upload Signed Review',
  record_probation_outcome: 'Record Probation Outcome',
  decide_probation_outcome: 'Decide Probation Outcome',
  chase_overdue_hr_reviews: 'Overdue Performance Reviews',
  chase_dept_overdue_hr_reviews: 'Department Overdue Reviews',
  // Standing finance-api tasks whose subject is a set of NC rows, not a
  // document: services/jv_validation_tasks.py and ap_duplicate_invoice_tasks.py.
  resolve_jv_validation: 'Resolve JV Validation Findings',
  resolve_ap_duplicate_invoice: 'Resolve Duplicate NC Invoices',
}

// finance-api's standing tasks. document_id is the sync RUN that raised them,
// not a page, so each one opens the Finance page that lists its findings.
// Without this the DOC_PATH fallback yields EPMS /dashboard/<run-uuid>.
const FINANCE_TASK_PATH: Record<string, string> = {
  jv_validation: '/finance/jv-validation',
  ap_duplicate_invoice: '/finance/ap-duplicate-invoices',
}

const VMS_DOC_LABELS: Record<string, string> = {
  // 这一桶按 document_type 分组,除了审批还装着 check_out_visitor /
  // prepare_ppe(vms-api/app/services/visit_tasks.py),所以标签不能再叫
  // "Visit Approvals"。
  vms_visit: 'Visits',
  vms_train: 'Training Confirmations',
  vms_ppe:   'PPE Confirmations',
}

// Within-module group order. Keys are scoped by module in practice (an OA status
// never collides with an EPMS type), so one flat list is unambiguous. Unlisted
// keys fall to the end.
const GROUP_ORDER = [
  // EPMS
  'approve_pr', 'approve_po', 'approve_pa', 'approve_agr', 'sign_po', 'approve_budget_plan',
  'process_pa', 'place_order',
  'create_pr', 'create_po', 'create_pa', 'create_prepayment_pa',
  'acknowledge_gr', 'collect_goods', 'confirm_service_gr', 'confirm_receipt', 'confirm_period', 'gr_damage_report',
  'review_match', 'match_invoice', 'resolve_exception', 'attach_receipts', 'chase_agreement_invoice',
  'confirm_settlement',
  'import_erp_vendor', 'resolve_nc_sync_error',
  'revise_pr', 'revise_po', 'revise_pa', 'revise_agr', 'revise_po_signoff', 'revise_budget_plan',
  // Expense (OA my-actions statuses)
  'submitted', 'in_review', 'approved',
  // Expense rows only the EPMS feed carried (see oaTaskLabel)
  'approve_tra', 'approve_trv', 'approve_exp', 'approve_mil',
  'revise_tra', 'revise_trv', 'revise_exp', 'revise_mil', 'process_expense',
  // VMS
  'vms_visit', 'vms_train', 'vms_ppe',
]

// A service GR's first task is raised as acknowledge_gr but is a service
// confirmation, titled "Confirm Service Completion: GR-…" (epms-api
// crud/gr.py _create_ack_task); it is grouped with confirm_service_gr, not
// under Acknowledge Goods Receipt (ISS-0179).
function epmsGroupType(t: { type: string; title?: string | null }): string {
  return t.type === 'acknowledge_gr' && (t.title ?? '').startsWith('Confirm Service Completion')
    ? 'confirm_service_gr'
    : t.type
}

function humanize(s: string): string {
  return s.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

function TaskRow({ task }: { task: UnifiedTask }) {
  const style = MODULE_STYLE[task.module] ?? MODULE_STYLE.EPMS
  return (
    <a
      href={task.href}
      className={cn(
        cn(cardClass(), 'flex items-center gap-4 border-l-4 px-4 py-3.5 hover:shadow-teal-sm hover:border-l-primary-600 transition-all group'),
        style.border,
      )}
    >
      {/* Icon */}
      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-surface-subtle">
        {task.module === 'EPMS' && <Briefcase className="h-4 w-4 text-primary-500" />}
        {task.module === 'EXPENSE' && <CreditCard className="h-4 w-4 text-warning-fg" />}
        {task.module === 'VMS' && <UserCheck className="h-4 w-4 text-success-fg" />}
        {task.module === 'SALES' && <Store className="h-4 w-4 text-sky-500" />}
        {task.module === 'HR' && <UsersRound className="h-4 w-4 text-info-fg" />}
      </div>

      {/* Content */}
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2 mb-0.5">
          <span className={cn('text-2xs font-semibold', style.badge)}>
            {style.label}
          </span>
          <span className="text-2xs text-fg-muted">{timeAgo(task.createdAt)}</span>
          {task.urgent && (
            <Badge variant="danger" size="sm">Urgent</Badge>
          )}
        </div>
        <p className="text-sm font-medium text-fg truncate">{task.title}</p>
        <p className="mt-0.5 font-mono text-2xs text-fg-muted">{task.docNumber}</p>
        {task.note && <p className="mt-0.5 text-xs text-fg-muted line-clamp-2">{task.note}</p>}
      </div>

      {/* Amount */}
      {task.amount != null && (
        <div className="shrink-0 text-right">
          <p className="text-sm font-mono font-semibold text-fg">
            {/* Currency before the number, "CA$226.00" (ISS-0307 money rule). */}
            {formatMoney(task.amount, task.currency)}
          </p>
        </div>
      )}

      <ArrowRight className="h-4 w-4 shrink-0 text-fg-faint group-hover:text-primary-500 transition-colors" />
    </a>
  )
}

// ── Platform Health widget ────────────────────────────────────────────────────

function PlatformHealth({
  epmsHealth, oaHealth,
}: {
  epmsHealth: { ok: boolean; latencyMs: number } | undefined
  oaHealth: { ok: boolean; latencyMs: number } | undefined
}) {
  const allOk = epmsHealth?.ok && oaHealth?.ok
  const onlineCount = [epmsHealth?.ok, oaHealth?.ok].filter(Boolean).length
  const avgLatency = epmsHealth && oaHealth
    ? Math.round((epmsHealth.latencyMs + oaHealth.latencyMs) / 2)
    : epmsHealth?.latencyMs ?? oaHealth?.latencyMs ?? 0

  const latencyPct = Math.min(100, Math.max(5, 100 - (avgLatency / 5)))
  const services = [
    { label: 'EPMS API',    ok: epmsHealth?.ok ?? null, ms: epmsHealth?.latencyMs },
    { label: 'Expense API', ok: oaHealth?.ok  ?? null, ms: oaHealth?.latencyMs   },
  ]

  return (
    <Card className="p-5">
      <div className="flex items-center justify-between mb-4">
        <h3 className="text-sm font-semibold text-fg flex items-center gap-2">
          <Activity className="h-4 w-4 text-fg-muted" />
          Platform Health
        </h3>
        {allOk
          ? <CheckCircle2 className="h-5 w-5 text-success-fg" />
          : <AlertCircle className="h-5 w-5 text-warning-fg" />
        }
      </div>

      {/* Uptime row */}
      <div className="mb-3">
        <div className="flex justify-between text-xs mb-1">
          <span className="text-fg-muted">Services Online</span>
          <span className="font-semibold text-fg">{onlineCount}/2</span>
        </div>
        <div className="h-1.5 w-full rounded-full bg-surface-sunken">
          <div
            className={cn('h-1.5 rounded-full transition-all', onlineCount === 2 ? 'bg-primary-500' : onlineCount === 1 ? 'bg-warning-400' : 'bg-danger-400')}
            style={{ width: `${(onlineCount / 2) * 100}%` }}
          />
        </div>
      </div>

      {/* Response time */}
      <div className="mb-4">
        <div className="flex justify-between text-xs mb-1">
          <span className="text-fg-muted">Avg. Response Time</span>
          <span className="font-semibold text-fg">{avgLatency}ms</span>
        </div>
        <div className="h-1.5 w-full rounded-full bg-surface-sunken">
          <div
            className={cn(
              'h-1.5 rounded-full transition-all',
              avgLatency < 200 ? 'bg-success-solid' : avgLatency < 500 ? 'bg-warning-400' : 'bg-danger-400',
            )}
            style={{ width: `${latencyPct}%` }}
          />
        </div>
      </div>

      {/* Per-service status */}
      <div className="space-y-2 border-t border-line-subtle pt-3">
        {services.map((svc) => (
          <div key={svc.label} className="flex items-center justify-between text-xs">
            <div className="flex items-center gap-2">
              <div className={cn(
                'h-1.5 w-1.5 rounded-full',
                svc.ok === null ? 'bg-line-strong' : svc.ok ? 'bg-success-solid' : 'bg-danger-solid',
              )} />
              <span className="text-fg-secondary">{svc.label}</span>
            </div>
            <span className={cn('text-2xs', svc.ok ? 'text-fg-muted' : 'text-danger-fg')}>
              {svc.ok === null ? '—' : svc.ok ? `${svc.ms}ms` : 'Offline'}
            </span>
          </div>
        ))}
      </div>

      {/* Status banner */}
      <div className={cn(
        'mt-3 flex items-center gap-2 rounded-lg px-3 py-2',
        allOk ? 'bg-success-soft' : 'bg-warning-soft',
      )}>
        <Cloud className={cn('h-4 w-4 shrink-0', allOk ? 'text-success-fg' : 'text-warning-fg')} />
        <p className={cn('text-xs font-medium', allOk ? 'text-success-fg' : 'text-warning-fg')}>
          {allOk ? 'All systems are operational.' : 'Some services are degraded.'}
        </p>
      </div>
    </Card>
  )
}

// ── Recent Activity widget ────────────────────────────────────────────────────

function RecentActivity({ tasks }: { tasks: UnifiedTask[] }) {
  const recent = tasks.slice(0, 5)
  return (
    <Card className="p-5">
      <h3 className="mb-4 text-sm font-semibold text-fg">Recent Activity</h3>
      {recent.length === 0 ? (
        <p className="text-xs text-fg-muted text-center py-4">No recent activity</p>
      ) : (
        <div className="space-y-3">
          {recent.map((t) => (
            <a key={t.id} href={t.href} className="flex items-start gap-2.5 group">
              <div className="mt-1 h-2 w-2 shrink-0 rounded-full bg-success-solid" />
              <div className="flex-1 min-w-0">
                <p className="text-xs font-medium text-fg leading-snug truncate group-hover:text-primary-600 transition-colors">
                  {t.title}
                </p>
                <p className="text-2xs text-fg-muted font-mono">{t.docNumber}</p>
              </div>
              <span className="shrink-0 text-2xs text-fg-muted">{timeAgo(t.createdAt)}</span>
            </a>
          ))}
        </div>
      )}
    </Card>
  )
}

// ── Portal Home ───────────────────────────────────────────────────────────────

export default function PortalHome() {
  const auth = useAuthStore()
  const session = buildSession(auth)
  const perms = useRolePermissions().data?.permissions
  const role = auth.user?.role ?? null
  const hasFinanceAccess =
    role === 'system_admin' ||
    FINANCE_ACCESS_PERMS.some((p) => !!perms?.[p])
  const hasBookingAccess =
    role === 'system_admin' ||
    BOOKING_ACCESS_PERMS.some((p) => !!perms?.[p])
  // MRP visibility mirrors the sidebar (navConfig: gated on mrp.report.view,
  // every MRP page's on-load reads need it); system_admin sees everything.
  const hasMrpAccess =
    role === 'system_admin' || !!perms?.['mrp.report.view']
  // Inventory mirrors the sidebar (navConfig: gated on inventory.view).
  const hasInventoryAccess =
    role === 'system_admin' || !!perms?.['inventory.view']
  // Sales mirrors the sidebar (navConfig: any of the seven sales.* keys).
  const hasSalesAccess =
    role === 'system_admin' ||
    SALES_ACCESS_PERMS.some((p) => !!perms?.[p])
  const [mobileOpen, setMobileOpen] = useState(false)
  const [collapsed, toggleCollapsed] = usePortalSidebarCollapsed()
  // Task Inbox groups the user folded away: a module ("EXPENSE") or one of its
  // type groups ("EXPENSE:approved"). All open on load, like the EPMS Task
  // Inbox (EPMS.md: "group headers collapse"; ISS-0223 / ISS-0306, 30/11).
  const [foldedGroups, setFoldedGroups] = useState<Set<string>>(new Set())
  const toggleGroup = (key: string) => setFoldedGroups((s) => {
    const next = new Set(s)
    if (next.has(key)) next.delete(key); else next.add(key)
    return next
  })

  const epmsHealth = useHealthCheck(EPMS_API, '/api/v1/health', 'epms')
  const oaHealth   = useHealthCheck(OA_API,   '/health',        'oa')
  const epmsTasks  = useEpmsTasks()
  const oaTasks    = useOaTasks()
  const oaStatuses = useOaClaimStatuses(epmsTasks.data?.items)

  const epmsHref = session ? `${EPMS_URL}/dashboard#__session=${session}` : EPMS_URL
  // OA lands on its Task Inbox (/tasks); /pa is the retired Payment Application
  // route (PORTAL.md PL-006, ISS-0306 point 6).
  const oaHref   = session ? `${OA_URL}/tasks#__session=${session}`        : OA_URL
  const vmsHref  = session ? `${VMS_URL}/#__session=${session}`            : VMS_URL
  // Land on Finance root; the Finance app redirects to the first page the user
  // can access (don't deep-link to /finance/ap which needs view_finance).
  const financeHref = session ? `${FINANCE_URL}/#__session=${session}` : FINANCE_URL
  const bookingHref = session ? `${BOOKING_URL}/#__session=${session}` : BOOKING_URL
  // Bare MRP root (redirects to its default page) — same shape as navConfig's
  // resolveNavHref('mrp'), separate origin so the session fragment rides along.
  const mrpHref = session ? `${MRP_URL}/#__session=${session}` : MRP_URL
  const inventoryHref = session ? `${INVENTORY_URL}/#__session=${session}` : INVENTORY_URL
  const salesHref = session ? `${SALES_URL}/#__session=${session}` : SALES_URL
  const hrHref = session ? `${HR_URL}/#__session=${session}` : HR_URL

  const allTasks = useMemo<UnifiedTask[]>(() => {
    const withSession = (url: string) => (session ? `${url}#__session=${session}` : url)

    // OA expense/PA tasks own their links — list them first so dedup keeps the
    // OA-sourced row (nicer title) over the same task echoed by the EPMS feed.
    const oaRows = (oaTasks.data?.items ?? []).map((t): UnifiedTask => ({
      id: `oa-${t.id}`,
      module: 'EXPENSE',
      title: `${CLAIM_TYPE_LABEL[t.claim_type] ?? t.claim_type} — ${STATUS_LABEL[t.status] ?? t.status}`,
      docNumber: t.claim_number,
      dedupKey: t.claim_number,
      amount: t.net_amount,
      currency: t.currency,
      urgent: false,
      href: withSession(`${OA_URL}/expenses/${t.id}`),
      createdAt: t.submitted_at ?? t.created_at,
      groupKey: t.status,
      groupLabel: STATUS_LABEL[t.status] ?? humanize(t.status),
    }))

    const epmsRows = (epmsTasks.data?.items ?? []).map((t): UnifiedTask => {
      const isVms = VMS_DOC_TYPES.has(t.document_type)
      const oaPath = oaPathFor(t.document_type)
      let module: UnifiedTask['module'] = 'EPMS'
      let base = EPMS_URL
      let path: string
      // Set when the destination is a Portal page rather than a module's.
      let selfHref: string | null = null
      if (t.document_type === 'nc_sync') {
        // NC purchase-sync errors. The subject is an NC order that is NOT in
        // EPMS, so there is nothing to open — link to where the error is fixed:
        // the vendor registry for a missing ERP supplier, Portal's own NC
        // Purchase Sync admin panel for everything else. Without this branch
        // DOC_PATH's fallback yields EPMS /dashboard/<run-uuid>, a dead card.
        if (t.type === 'import_erp_vendor') {
          path = '/vendors'
        } else {
          path = ''
          selfHref = '/admin?section=nc_sync'
        }
      } else if (t.document_type === 'sales') {
        // Sales tasks: document_id is derived from the problem key, not a record.
        // The key (document_number) opens the Sales page /inbox/<key>, which
        // shows the order, transfer, file or connection the task is about.
        module = 'SALES'; base = SALES_URL
        path = `/inbox/${encodeURIComponent(t.document_number)}`
      } else if (t.document_type === 'nc_person') {
        path = ''
        selfHref = '/mdm/staff/nc-todo'
      } else if (t.document_type === 'hr_review') {
        // HR module: the review opens in the HR app (hr-api decides who may see it).
        module = 'HR'; base = HR_URL
        path = `/performance/reviews/${t.document_id}`
      } else if (t.document_type === 'hr_cycle') {
        // A review cycle's one task per reviewer (PR-CYC-12): their To do list.
        module = 'HR'; base = HR_URL
        path = '/performance/todo'
      } else if (t.document_type === 'hr_overdue') {
        // HR's weekly count of overdue reviews: the Overdue view.
        module = 'HR'; base = HR_URL
        path = '/performance/overdue'
      } else if (t.document_type === 'hr_deptdue') {
        // A department manager's weekly count of their department's overdue reviews.
        module = 'HR'; base = HR_URL
        path = '/performance/team/overdue'
      } else if (isVms) {
        module = 'VMS'; base = VMS_URL
        path = vmsDeeplinkPath(t.document_type, t.document_id)
      } else if (oaPath) {
        // OA-owned doc surfaced via approval-api → deep-link into OA, not EPMS.
        module = 'EXPENSE'; base = OA_URL
        path = `${oaPath}/${t.document_id}`
      } else if (FINANCE_TASK_PATH[t.document_type]) {
        base = FINANCE_URL
        path = FINANCE_TASK_PATH[t.document_type]
      } else if (t.document_type.toLowerCase() === 'budget_plan') {
        // Budget is owned by the Finance module — deep-link into Finance (which
        // wraps the EPMS plan editor in Portal chrome), not bare EPMS.
        base = FINANCE_URL
        path = `/budget/plans/${t.document_id}`
      } else if (t.type === 'create_pa' || t.type === 'create_prepayment_pa') {
        // Same targets as the EPMS Task Inbox (epms/src/lib/taskTypes.ts
        // taskHref): both anchor on the PO and open New PA pre-filled with it
        // (PRD §3.9.2) — not PO Detail (ISS-0186).
        path = `/pa/create?poId=${t.document_id}`
      } else if (t.type === 'confirm_receipt') {
        // Confirm goods receipt / service completion: New GR pre-filled for
        // the PO (§3.9.2, GR-L-002), as in the EPMS Task Inbox (ISS-0186).
        path = `/gr/new?poId=${t.document_id}`
      } else {
        path = `${DOC_PATH[t.document_type] ?? '/dashboard'}/${t.document_id}`
      }
      // Budget plans all share the synthetic number "BP-FY<year>", so dedup must
      // key on the plan id (document_id) — otherwise every cost center's plan
      // collapses into a single row. Other doc types keep numbering by docNumber
      // so an OA claim and its EPMS echo still merge.
      // VMS tasks never echo from the OA feed, and their numbers are not unique
      // (a visitor's training and PPE tasks share one; two visits by the same
      // visitor share one) — keying on the number hid real tasks. Key on the
      // task itself.
      // An HR review can have two tasks open at once under one number (one
      // checkpoint waiting for the employee, the next being assessed): key on
      // the task, like VMS.
      const dedupKey = isVms || t.document_type.startsWith('hr_')
        ? `${t.document_type}:${t.id}`
        : t.document_type.toLowerCase() === 'budget_plan'
        ? `budget_plan:${t.document_id}`
        : t.document_number
      let groupKey: string
      let groupLabel: string
      if (module === 'VMS') {
        groupKey = t.document_type
        groupLabel = VMS_DOC_LABELS[t.document_type] ?? humanize(t.document_type)
      } else if (module === 'EXPENSE') {
        // OA-owned, surfaced via approval-api: INB-002 groups OA rows by claim
        // status, read from OA (useOaClaimStatuses). A status outside the three
        // INB-002 groups (e.g. returned → a Revise task), or one not loaded yet,
        // falls back to the engine task type under its full name.
        const st = oaStatuses.data?.[t.document_id]
        if (st && ['submitted', 'in_review', 'approved'].includes(st)) {
          groupKey = st
          groupLabel = STATUS_LABEL[st]
        } else {
          groupKey = t.type
          groupLabel = oaTaskLabel(t.type, t.document_type)
        }
      } else {
        // EPMS-owned: bucket by engine task type, as the EPMS Task Inbox does
        // (epms/src/lib/taskTypes.ts taskGroupType).
        groupKey = epmsGroupType(t)
        groupLabel = EPMS_TYPE_LABELS[groupKey] ?? humanize(groupKey)
      }
      return {
        id: `epms-${t.id}`,
        module,
        title: t.title,
        docNumber: t.document_number,
        dedupKey,
        amount: t.amount,
        // The EPMS task feed carries each document's currency (ISS-0315);
        // OA claims and VMS come without one and stay CAD.
        currency: t.currency ?? 'CAD',
        urgent: t.priority === 'urgent',
        href: selfHref ?? withSession(`${base}${path}`),
        createdAt: t.created_at,
        groupKey,
        groupLabel,
        note: EPMS_DESCRIPTION_IN_ROW.has(t.type) ? t.description : null,
      }
    })

    // Dedup: the same expense claim can appear in both feeds (OA my-actions +
    // approval-api via EPMS). Keep the first occurrence by dedup key.
    const seen = new Set<string>()
    return [...oaRows, ...epmsRows]
      .filter((t) => {
        const key = t.dedupKey || t.id
        if (seen.has(key)) return false
        seen.add(key)
        return true
      })
      .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime())
  }, [epmsTasks.data, oaTasks.data, oaStatuses.data, session])

  const taskCount = allTasks.length
  const firstName = auth.user?.full_name?.split(' ')[0] ?? 'there'

  const isLoading = epmsTasks.isLoading || oaTasks.isLoading

  const MODULES: ModuleCardProps[] = [
    {
      ...moduleCard('epms'),
      href: epmsHref,
      healthy: epmsHealth.data?.ok,
      loading: epmsHealth.isLoading,
    },
    {
      ...moduleCard('oa'),
      href: oaHref,
      healthy: oaHealth.data?.ok,
      loading: oaHealth.isLoading,
    },
    // HR: every signed-in user has reviews of their own or reviews to write.
    {
      ...moduleCard('hr'),
      href: hrHref,
      healthy: undefined,
      loading: false,
    },
    ...(hasFinanceAccess ? [{
      ...moduleCard('finance'),
      href: financeHref,
      healthy: undefined,
      loading: false,
    }] : []),
    // Row break: with the 3-column grid, EPMS/OA/Finance fill row 1;
    // VMS + Meeting Rooms flow onto row 2.
    {
      ...moduleCard('vms'),
      href: vmsHref,
      // No health check yet — vms-api healthcheck wiring lands in W7.
      healthy: undefined,
      loading: false,
    },
    ...(hasBookingAccess ? [{
      ...moduleCard('booking'),
      href: bookingHref,
      healthy: undefined,
      loading: false,
    }] : []),
    ...(hasMrpAccess ? [{
      ...moduleCard('mrp'),
      href: mrpHref,
      healthy: undefined,
      loading: false,
    }] : []),
    ...(hasInventoryAccess ? [{
      ...moduleCard('inventory'),
      href: inventoryHref,
      healthy: undefined,
      loading: false,
    }] : []),
    ...(hasSalesAccess ? [{
      ...moduleCard('sales'),
      href: salesHref,
      healthy: undefined,
      loading: false,
    }] : []),
  ]

  return (
    // The Shell Sidebar draws its own mobile backdrop.
    <div className="flex h-screen overflow-hidden bg-canvas">

      {/* ── Sidebar ─────────────────────────────── */}
      <PortalSidebar
        activeKey="portal:/"
        epmsHref={epmsHref} oaHref={oaHref} vmsHref={vmsHref} financeHref={financeHref} bookingHref={bookingHref} session={session}
        userRole={auth.user?.role ?? null} perms={perms}
        mobileOpen={mobileOpen} onClose={() => setMobileOpen(false)}
        collapsed={collapsed} onToggleCollapse={toggleCollapsed}
      />

      {/* ── Main area ───────────────────────────── */}
      <div className="flex flex-1 flex-col overflow-hidden min-w-0">
        <TopHeader session={session} onMobileMenuToggle={() => setMobileOpen(v => !v)} />

        <main data-print-page="" className="flex-1 overflow-y-auto p-4 md:p-6">
          <div className="w-full">
            <div className="grid grid-cols-1 xl:grid-cols-[1fr_280px] gap-6">

              {/* ── Left: main content ──────────────── */}
              <div className="flex flex-col gap-6 min-w-0">

                {/* Welcome + actions */}
                <div className="flex items-start justify-between">
                  <div>
                    <h1 className="text-2xl font-semibold text-fg">
                      Welcome back, {firstName}
                    </h1>
                    <p className="mt-1 text-sm text-fg-muted">
                      {isLoading
                        ? 'Loading your tasks…'
                        : taskCount > 0
                          ? `You have ${taskCount} pending task${taskCount > 1 ? 's' : ''} across your modules.`
                          : 'All caught up — no pending tasks.'}
                    </p>
                  </div>
                </div>

                {/* Module cards */}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 auto-rows-fr gap-3 max-w-5xl">
                  {MODULES.map((m) => (
                    <ModuleCard
                      key={m.label}
                      icon={m.icon}
                      iconBg={m.iconBg}
                      label={m.label}
                      description={m.description}
                      href={m.href}
                      healthy={m.healthy}
                      loading={m.loading}
                      comingSoon={m.comingSoon}
                    />
                  ))}
                </div>

                {/* Task inbox */}
                <div>
                  <div className="flex items-center justify-between mb-3">
                    <div className="flex items-center gap-2">
                      <h2 className="text-base font-semibold text-fg">My Task Inbox</h2>
                      {taskCount > 0 && (
                        <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-accent-fill px-1.5 text-2xs font-semibold text-fg-on-accent-fill">
                          {taskCount > 99 ? '99+' : taskCount}
                        </span>
                      )}
                    </div>
                    {taskCount > 0 && (
                      <Button variant="link" className="text-xs">
                        Mark all as read
                      </Button>
                    )}
                  </div>

                  {isLoading ? (
                    <div className="space-y-2">
                      {[1, 2, 3].map((i) => (
                        <div key={i} className="h-[68px] animate-pulse rounded-xl bg-surface-sunken" />
                      ))}
                    </div>
                  ) : allTasks.length === 0 ? (
                    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-line bg-surface py-14 text-center">
                      <CheckCircle2 className="h-10 w-10 text-primary-200 mb-3" />
                      <p className="font-medium text-fg-secondary">All caught up!</p>
                      <p className="mt-1 text-sm text-fg-muted">No pending tasks across any module.</p>
                    </div>
                  ) : (
                    <div className="space-y-6">
                      {MODULE_ORDER.map((mod) => {
                        const modTasks = allTasks.filter((t) => t.module === mod)
                        if (modTasks.length === 0) return null
                        const groups = groupTasks(
                          modTasks,
                          (t) => t.groupKey,
                          (_k, sample) => sample.groupLabel,
                          GROUP_ORDER,
                        )
                        const style = MODULE_STYLE[mod]
                        const modFolded = foldedGroups.has(mod)
                        return (
                          <div key={mod} className="space-y-3">
                            {/* Module header: click folds the whole module (chevron, as EPMS). */}
                            <div className="border-b border-line pb-1">
                              <Button
                                variant="subtle"
                                size="sm"
                                onClick={() => toggleGroup(mod)}
                                aria-expanded={!modFolded}
                                className="-ml-2 gap-2 px-2"
                              >
                                {modFolded
                                  ? <ChevronRight className="h-4 w-4 text-fg-muted" />
                                  : <ChevronDown className="h-4 w-4 text-fg-muted" />}
                                <span className={cn('text-xs font-semibold', style.badge)}>
                                  {MODULE_HEADING[mod]}
                                </span>
                                <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-surface-sunken px-1.5 text-2xs font-semibold text-fg-muted">
                                  {modTasks.length}
                                </span>
                              </Button>
                            </div>
                            {/* Type sub-groups, each folds on its own (EPMS TaskInboxPage). */}
                            {!modFolded && groups.map((group) => {
                              const groupKey = `${mod}:${group.key}`
                              const groupFolded = foldedGroups.has(groupKey)
                              return (
                                <section key={group.key}>
                                  <Button
                                    variant="subtle"
                                    size="sm"
                                    onClick={() => toggleGroup(groupKey)}
                                    aria-expanded={!groupFolded}
                                    className="-ml-2 mb-1.5 gap-2 px-2"
                                  >
                                    {groupFolded
                                      ? <ChevronRight className="h-4 w-4 text-fg-muted" />
                                      : <ChevronDown className="h-4 w-4 text-fg-muted" />}
                                    <h3 className="text-xs font-semibold text-fg-secondary">{group.label}</h3>
                                    <span className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-surface-sunken px-1 text-2xs font-semibold text-fg-muted">
                                      {group.items.length}
                                    </span>
                                  </Button>
                                  {!groupFolded && (
                                    <div className="space-y-2">
                                      {group.items.map((task) => (
                                        <TaskRow key={task.id} task={task} />
                                      ))}
                                    </div>
                                  )}
                                </section>
                              )
                            })}
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
              </div>

              {/* ── Right: widgets ──────────────────── */}
              <div className="flex flex-col gap-4 xl:min-w-[280px]">
                <PlatformHealth
                  epmsHealth={epmsHealth.data}
                  oaHealth={oaHealth.data}
                />
                <RecentActivity tasks={allTasks} />
              </div>

            </div>
          </div>
        </main>
      </div>
    </div>
  )
}
