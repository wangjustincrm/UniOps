/** Small shared pieces for the Freight pages (badges, modal, selects, dates). */
import { Badge } from '@/components/ui/badge'
import type { ApiCostCenter } from '@/services/cost_centers'
import type { ApiDepartment } from '@/services/departments'
import type { MatchStatus } from '@/services/freight'
import { billedBeforeLabel } from './shipmentInvoices'

import { Select, Modal as ShellModal, type BadgeTone } from '@uniops/shell'
export const SELECT_CLS =
  'h-10 rounded-md border border-line-strong bg-surface px-3 text-sm text-fg-secondary focus:outline-none focus:ring-2 focus:ring-primary-600 disabled:bg-surface-subtle disabled:text-fg-muted'
export const SELECT_SM_CLS =
  'h-8 rounded-md border border-line-strong bg-surface px-2 text-xs text-fg-secondary focus:outline-none focus:ring-2 focus:ring-primary-600 disabled:bg-surface-subtle disabled:text-fg-muted'
export const INPUT_SM_CLS =
  'h-8 rounded-md border border-line-strong bg-surface px-2 text-xs text-fg focus:outline-none focus:ring-2 focus:ring-primary-600'
export const TH_CLS = 'px-3 py-2.5 text-left text-xs font-semibold text-fg-muted whitespace-nowrap'

// ─── Badges ───────────────────────────────────────────────────────────────────

type Variant = BadgeTone

const SHIPMENT_STATUS: Record<string, { label: string; variant: Variant }> = {
  pending: { label: 'Pending', variant: 'warning' },
  billed: { label: 'Billed', variant: 'success' },
  void: { label: 'Void', variant: 'outline' },
}

export function ShipmentStatusBadge({ status }: { status: string }) {
  const c = SHIPMENT_STATUS[status] ?? { label: status, variant: 'neutral' as const }
  return <Badge variant={c.variant} dot>{c.label}</Badge>
}

const INVOICE_STATUS: Record<string, { label: string; variant: Variant }> = {
  unmatched: { label: 'Matching', variant: 'warning' },
  matched: { label: 'Matched', variant: 'success' },
  paid: { label: 'Paid', variant: 'dark' },
}

export function FreightInvoiceStatusBadge({ status }: { status: string }) {
  const c = INVOICE_STATUS[status] ?? { label: status, variant: 'neutral' as const }
  return <Badge variant={c.variant} dot>{c.label}</Badge>
}

/** Marks a courier invoice (match_route='freight') in the general invoice lists. */
export function FreightRouteBadge({ className }: { className?: string }) {
  return (
    <Badge variant="accent" size="sm" className={className}>
      Freight
    </Badge>
  )
}

/** Marks an invoice matched for a Direct PA (match_route='direct') in the lists. */
export function DirectRouteBadge({ className }: { className?: string }) {
  return (
    <Badge variant="warning" size="sm" className={className}>
      Direct
    </Badge>
  )
}

/** Marks a project-related shipment (FRT-019) wherever its department / cost center would show. */
export function ProjectBadge({ className }: { className?: string }) {
  return (
    <Badge variant="blue" size="sm" className={className}>
      Project
    </Badge>
  )
}

/** `className` lets a narrow column wrap a long label, e.g. the courier invoice
 *  table, which must fit its card (ISS-0310). */
export function MatchBadge({ status, previouslyBilledOn, className }: { status: MatchStatus | string; previouslyBilledOn?: string | null; className?: string }) {
  switch (status) {
    case 'auto':
      return <Badge variant="success" className={className}>Matched</Badge>
    case 'manual':
      return <Badge variant="info" className={className}>Set by hand</Badge>
    case 'default':
      return <Badge variant="neutral" className={className}>Carrier default</Badge>
    case 'unregistered':
      return <Badge variant="warning" className={className}>Not registered</Badge>
    case 'duplicate_billing':
      // Shown as the server sends it, e.g. "X, Z ($15.00)" — not a date (ISS-0294).
      return <Badge variant="danger" className={className}>{billedBeforeLabel(previouslyBilledOn)}</Badge>
    case 'unmatched':
      return <Badge variant="warning" className={className}>Needs a cost center</Badge>
    case 'project':
      return <Badge variant="warning" className={className}>Project — confirm cost center</Badge>
    default:
      return <Badge variant="neutral" className={className}>{status}</Badge>
  }
}

export const CHARGE_TYPE_LABEL: Record<string, string> = {
  shipment: 'Shipment',
  pickup: 'Pickup',
  fee: 'Fee',
  adjustment: 'Adjustment',
}

// ─── Modal (portal, same look as the PA approval dialog) ─────────────────────

export function Modal({ title, subtitle, onClose, children, wide = false }: {
  title: string; subtitle?: string; onClose: () => void; children: React.ReactNode; wide?: boolean
}) {
  return (
    <ShellModal
      open
      onClose={onClose}
      // Closed only by its buttons, as before.
      closeOnEscape={false}
      size="full"
      className={wide ? 'max-w-6xl' : 'max-w-lg'}
      title={title}
      description={subtitle}
    >
      {children}
    </ShellModal>
  )
}

// ─── Cost-center select (grouped by department) ─────────────────────────────

export function CostCenterSelect({
  value, onChange, costCenters, departments, departmentId, disabled, className, placeholder = 'Select cost center…',
}: {
  value: string
  onChange: (id: string) => void
  costCenters: ApiCostCenter[]
  departments: ApiDepartment[]
  /** Restrict to one department (no grouping then). */
  departmentId?: string
  disabled?: boolean
  className?: string
  placeholder?: string
}) {
  const active = costCenters.filter((c) => c.is_active || c.id === value)
  const label = (c: ApiCostCenter) => `${c.code} — ${c.name}`
  if (departmentId) {
    return (
      <Select value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={className}>
        <option value="">{placeholder}</option>
        {active.filter((c) => c.department_id === departmentId).map((c) => (
          <option key={c.id} value={c.id}>{label(c)}</option>
        ))}
      </Select>
    )
  }
  const deptName = new Map(departments.map((d) => [d.id, d.name]))
  const groups = new Map<string, ApiCostCenter[]>()
  for (const c of active) {
    const k = deptName.get(c.department_id) ?? 'Other'
    groups.set(k, [...(groups.get(k) ?? []), c])
  }
  const sorted = [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0]))
  return (
    <Select value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled} className={className}>
      <option value="">{placeholder}</option>
      {sorted.map(([dept, ccs]) => (
        <optgroup key={dept} label={dept}>
          {ccs.map((c) => <option key={c.id} value={c.id}>{label(c)}</option>)}
        </optgroup>
      ))}
    </Select>
  )
}

// ─── Dates (date-only strings never go through new Date(string)) ────────────

const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/

/** "2026-10-19" + 30 → "2026-11-18", computed on the calendar, not in UTC. */
export function addDaysISO(dateOnly: string, days: number): string {
  const m = DATE_ONLY.exec(dateOnly)
  if (!m) return ''
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + days)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

export function isDateOnly(v: string | null | undefined): v is string {
  return !!v && DATE_ONLY.test(v)
}

/** Whole days since a real timestamp (created_at is a datetime, not a date). */
export function daysSince(timestamp: string): number {
  const t = new Date(timestamp).getTime()
  if (isNaN(t)) return 0
  return Math.floor((Date.now() - t) / 86_400_000)
}

/** Money as a number, tolerant of the Decimal-as-string wire format. */
export const num = (v: string | number | null | undefined): number => {
  const n = Number(v ?? 0)
  return isNaN(n) ? 0 : n
}

/** Round to cents to avoid 0.1 + 0.2 noise in the live checks. */
export const cents = (n: number): number => Math.round(n * 100) / 100

export function errorMessage(err: unknown, fallback = 'Something went wrong'): string {
  return err instanceof Error ? err.message : fallback
}
