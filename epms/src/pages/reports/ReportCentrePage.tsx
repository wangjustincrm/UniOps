import { useState } from 'react'
import {
  FileText, ShoppingCart, PackageCheck, Receipt, CreditCard,
  PiggyBank, Store, Download, AlertCircle,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn, todayISO } from '@/lib/utils'
import { downloadCsv } from '@/lib/api'
import { useVendors } from '@/hooks/useVendors'
import { useCostCenters } from '@/hooks/useCostCenters'
import { useConfig, useRolePermissions } from '@/hooks/useConfig'
import { useAuthStore } from '@/stores/auth.store'
import { dateRangeParams, visibleReports, type ReportKey } from '@/lib/reportCentre'

import { Checkbox, Input, Select, Card } from '@uniops/shell'
// ─── Shared filter state types ────────────────────────────────────────────────

interface DateRange { date_from: string; date_to: string }
type Params = Record<string, string | number | boolean | null | undefined>

// ─── Status options per domain ────────────────────────────────────────────────

const PR_STATUSES = [
  { value: 'draft', label: 'Draft' },
  { value: 'submitted', label: 'Submitted' },
  { value: 'in_review', label: 'In Review' },
  { value: 'approved', label: 'Approved' },
  { value: 'returned', label: 'Returned' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'paid', label: 'Paid / Closed' },
]

const PO_STATUSES = [
  { value: 'draft', label: 'Draft' },
  { value: 'submitted', label: 'Submitted' },
  { value: 'in_review', label: 'In Review' },
  { value: 'approved', label: 'Approved' },
  { value: 'issued', label: 'Issued' },
  { value: 'closed', label: 'Closed' },
  { value: 'cancelled', label: 'Cancelled' },
]

const GR_STATUSES = [
  { value: 'pending_ack', label: 'Pending Acknowledgement' },
  { value: 'collection_pending', label: 'Collection Pending' },
  { value: 'collected', label: 'Collected' },
  { value: 'confirmed', label: 'Confirmed' },
  { value: 'discrepancy', label: 'Discrepancy' },
]

const INVOICE_STATUSES = [
  { value: 'unmatched', label: 'Unmatched' },
  { value: 'matched', label: 'Matched' },
  { value: 'exception', label: 'Exception' },
  { value: 'approved', label: 'Approved' },
  { value: 'paid', label: 'Paid' },
]

const PA_STATUSES = [
  { value: 'draft', label: 'Draft' },
  { value: 'submitted', label: 'Submitted' },
  { value: 'in_review', label: 'In Review' },
  { value: 'approved', label: 'Approved' },
  { value: 'processed', label: 'Processed' },
  { value: 'cancelled', label: 'Cancelled' },
]

const PO_TYPES = [
  { value: '1', label: 'Raw Mat. / Packaging' },
  { value: '2', label: 'Consumables' },
  { value: '3', label: 'Spare Parts' },
  { value: '4', label: 'Service' },
  { value: '5', label: 'Fixed Asset' },
  { value: '6', label: 'Project' },
]

// ─── Shared UI helpers ────────────────────────────────────────────────────────

function DateRangeRow({ value, onChange }: { value: DateRange; onChange: (v: DateRange) => void }) {
  return (
    <div className="grid grid-cols-2 gap-2">
      <div className="flex flex-col gap-1">
        <label className="text-xs font-medium text-fg-muted">From</label>
        <Input type="date" value={value.date_from}
          onChange={(e) => onChange({ ...value, date_from: e.target.value })} />
      </div>
      <div className="flex flex-col gap-1">
        <label className="text-xs font-medium text-fg-muted">To</label>
        <Input type="date" value={value.date_to}
          onChange={(e) => onChange({ ...value, date_to: e.target.value })} />
      </div>
    </div>
  )
}

function StatusSelect({ options, value, onChange }: {
  options: { value: string; label: string }[]
  value: string
  onChange: (v: string) => void
}) {
  return (
    <div className="flex flex-col gap-1">
      <label className="text-xs font-medium text-fg-muted">Status</label>
      <Select className="w-full" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">All Statuses</option>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </Select>
    </div>
  )
}

// ─── Single Report Card ───────────────────────────────────────────────────────

function ReportCard({
  icon: Icon,
  title,
  description,
  children,
  onDownload,
  loading,
  error,
}: {
  icon: React.ComponentType<{ className?: string }>
  title: string
  description: string
  children?: React.ReactNode
  onDownload: () => void
  loading: boolean
  error: string | null
}) {
  return (
    <Card className="flex flex-col overflow-hidden">
      {/* Header */}
      <div className="flex items-start gap-3 px-5 py-4 border-b border-line-subtle">
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary-50">
          <Icon className="h-4.5 w-4.5 text-primary-600" />
        </div>
        <div>
          <p className="text-sm font-semibold text-fg">{title}</p>
          <p className="text-xs text-fg-muted mt-0.5">{description}</p>
        </div>
      </div>

      {/* Filters */}
      {children && (
        <div className="flex flex-col gap-3 px-5 py-4 bg-surface-subtle border-b border-line-subtle">
          {children}
        </div>
      )}

      {/* Footer */}
      <div className="flex items-center justify-between gap-3 px-5 py-3">
        {error ? (
          <span className="flex items-center gap-1.5 text-xs text-danger-fg">
            <AlertCircle className="h-3.5 w-3.5 shrink-0" />{error}
          </span>
        ) : <span />}
        <Button size="sm" onClick={onDownload} disabled={loading} loading={loading}
          icon={<Download className="h-3.5 w-3.5" />} className="ml-auto">
          {loading ? 'Exporting…' : 'Export CSV'}
        </Button>
      </div>
    </Card>
  )
}

// ─── Individual report panels ─────────────────────────────────────────────────

function PrReport() {
  const [dates, setDates] = useState<DateRange>({ date_from: '', date_to: '' })
  const [status, setStatus] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { data: ccData } = useCostCenters()
  const costCenters = ccData ?? []
  const [costCenterId, setCostCenterId] = useState('')

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      const params: Params = { ...dateRangeParams(dates), status: status || undefined, cost_center_id: costCenterId || undefined }
      await downloadCsv('/reports/pr', params, `pr-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={FileText} title="Purchase Requisitions" description="All PRs with line items, approval history, and cost center breakdown." onDownload={handleDownload} loading={loading} error={error}>
      <DateRangeRow value={dates} onChange={setDates} />
      <div className="grid grid-cols-2 gap-2">
        <StatusSelect options={PR_STATUSES} value={status} onChange={setStatus} />
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium text-fg-muted">Cost Center</label>
          <Select className="w-full" value={costCenterId} onChange={(e) => setCostCenterId(e.target.value)}>
            <option value="">All Cost Centers</option>
            {costCenters.map((cc) => <option key={cc.id} value={cc.id}>{cc.code} — {cc.name}</option>)}
          </Select>
        </div>
      </div>
    </ReportCard>
  )
}

function PoReport() {
  const [dates, setDates] = useState<DateRange>({ date_from: '', date_to: '' })
  const [status, setStatus] = useState('')
  const [poType, setPoType] = useState('')
  const [vendorId, setVendorId] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { data: vendorData } = useVendors()
  const vendors = vendorData?.items ?? []

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      const params: Params = { ...dateRangeParams(dates), status: status || undefined, po_type: poType ? Number(poType) : undefined, vendor_id: vendorId || undefined }
      await downloadCsv('/reports/po', params, `po-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={ShoppingCart} title="Purchase Orders" description="All POs with vendor, line items, type, and status history." onDownload={handleDownload} loading={loading} error={error}>
      <DateRangeRow value={dates} onChange={setDates} />
      <div className="grid grid-cols-2 gap-2">
        <StatusSelect options={PO_STATUSES} value={status} onChange={setStatus} />
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium text-fg-muted">PO Type</label>
          <Select className="w-full" value={poType} onChange={(e) => setPoType(e.target.value)}>
            <option value="">All Types</option>
            {PO_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
          </Select>
        </div>
      </div>
      <div className="flex flex-col gap-1">
        <label className="text-xs font-medium text-fg-muted">Vendor</label>
        <Select className="w-full" value={vendorId} onChange={(e) => setVendorId(e.target.value)}>
          <option value="">All Vendors</option>
          {vendors.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
        </Select>
      </div>
    </ReportCard>
  )
}

function GrReport() {
  const [dates, setDates] = useState<DateRange>({ date_from: '', date_to: '' })
  const [status, setStatus] = useState('')
  const [grType, setGrType] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      const params: Params = { ...dateRangeParams(dates), status: status || undefined, gr_type: grType || undefined }
      await downloadCsv('/reports/gr', params, `gr-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={PackageCheck} title="Goods Receipts" description="All GRs with type, status, discrepancies, and collection records." onDownload={handleDownload} loading={loading} error={error}>
      <DateRangeRow value={dates} onChange={setDates} />
      <div className="grid grid-cols-2 gap-2">
        <StatusSelect options={GR_STATUSES} value={status} onChange={setStatus} />
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium text-fg-muted">GR Type</label>
          <Select className="w-full" value={grType} onChange={(e) => setGrType(e.target.value)}>
            <option value="">All Types</option>
            <option value="physical">Physical</option>
            <option value="service">Service</option>
          </Select>
        </div>
      </div>
    </ReportCard>
  )
}

function InvoiceReport() {
  const [dates, setDates] = useState<DateRange>({ date_from: '', date_to: '' })
  const [status, setStatus] = useState('')
  const [vendorId, setVendorId] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { data: vendorData } = useVendors()
  const vendors = vendorData?.items ?? []

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      const params: Params = { ...dateRangeParams(dates), status: status || undefined, vendor_id: vendorId || undefined }
      await downloadCsv('/reports/invoices', params, `invoice-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={Receipt} title="Invoices" description="All supplier invoices with matching status, amounts, and tax." onDownload={handleDownload} loading={loading} error={error}>
      <DateRangeRow value={dates} onChange={setDates} />
      <StatusSelect options={INVOICE_STATUSES} value={status} onChange={setStatus} />
      <div className="flex flex-col gap-1">
        <label className="text-xs font-medium text-fg-muted">Vendor</label>
        <Select className="w-full" value={vendorId} onChange={(e) => setVendorId(e.target.value)}>
          <option value="">All Vendors</option>
          {vendors.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
        </Select>
      </div>
    </ReportCard>
  )
}

function PaReport() {
  const [dates, setDates] = useState<DateRange>({ date_from: '', date_to: '' })
  const [status, setStatus] = useState('')
  const [paType, setPaType] = useState('')
  const [vendorId, setVendorId] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const { data: vendorData } = useVendors()
  const vendors = vendorData?.items ?? []

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      const params: Params = { ...dateRangeParams(dates), status: status || undefined, pa_type: paType || undefined, vendor_id: vendorId || undefined }
      await downloadCsv('/reports/pa', params, `pa-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={CreditCard} title="Payment Applications" description="All PAs with prepayment settlements, approval chain, and amounts." onDownload={handleDownload} loading={loading} error={error}>
      <DateRangeRow value={dates} onChange={setDates} />
      <div className="grid grid-cols-2 gap-2">
        <StatusSelect options={PA_STATUSES} value={status} onChange={setStatus} />
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium text-fg-muted">PA Type</label>
          <Select className="w-full" value={paType} onChange={(e) => setPaType(e.target.value)}>
            <option value="">All Types</option>
            <option value="regular">Regular</option>
            <option value="prepayment">Prepayment</option>
          </Select>
        </div>
      </div>
      <div className="flex flex-col gap-1">
        <label className="text-xs font-medium text-fg-muted">Vendor</label>
        <Select className="w-full" value={vendorId} onChange={(e) => setVendorId(e.target.value)}>
          <option value="">All Vendors</option>
          {vendors.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
        </Select>
      </div>
    </ReportCard>
  )
}

function BudgetReport() {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      await downloadCsv('/reports/budget', undefined, `budget-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={PiggyBank} title="Budget Accounts" description="Full budget account hierarchy — L1 groups, L2 accounts, annual budget, committed, and actual spend." onDownload={handleDownload} loading={loading} error={error} />
  )
}

function VendorReport() {
  const [category, setCategory] = useState('')
  const [activeOnly, setActiveOnly] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // The same list Admin → Vendor Settings maintains and the vendor form offers,
  // so a category picked here is one a vendor can actually carry.
  const { data: config } = useConfig()
  const VENDOR_CATEGORIES = config?.vendor_categories ?? []

  const handleDownload = async () => {
    setLoading(true); setError(null)
    try {
      const params: Params = { category: category || undefined, active_only: activeOnly || undefined }
      await downloadCsv('/reports/vendors', params, `vendor-report-${todayISO()}.csv`)
    } catch (e) { setError((e as Error).message) }
    finally { setLoading(false) }
  }

  return (
    <ReportCard icon={Store} title="Vendors" description="Vendor master list with category, contact info, bank details, and active status." onDownload={handleDownload} loading={loading} error={error}>
      <div className="grid grid-cols-2 gap-2">
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium text-fg-muted">Category</label>
          <Select className="w-full" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All Categories</option>
            {VENDOR_CATEGORIES.map((c) => <option key={c} value={c}>{c}</option>)}
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium text-fg-muted">Active Filter</label>
          <label className="flex h-9 items-center gap-2 cursor-pointer">
            <Checkbox checked={activeOnly} onChange={(e) => setActiveOnly(e.target.checked)} />
            <span className="text-sm text-fg-secondary">Active vendors only</span>
          </label>
        </div>
      </div>
    </ReportCard>
  )
}

// ─── Page ─────────────────────────────────────────────────────────────────────

const REPORT_CARDS: Record<ReportKey, React.ComponentType> = {
  pr: PrReport,
  po: PoReport,
  gr: GrReport,
  invoices: InvoiceReport,
  pa: PaReport,
  budget: BudgetReport,
  vendors: VendorReport,
}

export default function ReportCentrePage() {
  // Only the cards this person may use (ISS-0361).
  const role = useAuthStore((s) => s.user?.role)
  const permsQuery = useRolePermissions()
  const cards = permsQuery.isLoading ? [] : visibleReports(role, permsQuery.data?.permissions)

  return (
    <div className="flex flex-col gap-6 max-w-5xl">
      <div>
        <h1 className="text-xl font-semibold text-fg">Report Centre</h1>
        <p className="text-sm text-fg-muted mt-1">Export data as CSV for each module. Apply filters to narrow the export scope. Each file contains the records you can open in EPMS.</p>
      </div>

      <div className={cn('grid gap-5', 'grid-cols-1 lg:grid-cols-2')}>
        {cards.map((key) => {
          const ReportPanel = REPORT_CARDS[key]
          return <ReportPanel key={key} />
        })}
      </div>
    </div>
  )
}
