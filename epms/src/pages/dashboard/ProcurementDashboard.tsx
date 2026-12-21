import { DashLink } from '@/components/dashboard/DashLink'
import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router-dom'
import { StatCard } from '@/components/dashboard/StatCard'
import { useDashboard } from '@/hooks/useDashboard'
import { useRolePermissions } from '@/hooks/useConfig'
import { useAuthStore } from '@/stores/auth.store'
import { formatAmount } from '@/lib/utils'
import { PageTitle, SortTh, useSortableRows, TBody, THead, Table, Td, Tr, cardClass, ClampText } from '@uniops/shell'
import { cn } from '@/lib/utils'
// Same status words and colours as the Purchase Orders list (ISS-0307: this
// table showed the raw lowercase status).
import { StatusBadge, statusLabel } from '@/components/ui/badge'
import type { DocumentStatus } from '@/types'

export default function ProcurementDashboard() {
  const { data } = useDashboard()
  const { user } = useAuthStore()
  const perms = useRolePermissions().data?.permissions
  const canCreatePo = user?.role === 'system_admin' || !!perms?.['epms.po.write']

  const kpi = (title: string) => data?.kpis.find((k) => k.title === title)
  // Recent-N widget, loaded whole: sorting the rows here is exact.
  const { rows: recentPos, sort, onSort } = useSortableRows(data?.recent_pos, {
    number: (p) => p.number,
    title: (p) => p.title,
    vendor_name: (p) => p.vendor_name,
    total: (p) => Number(p.total),
    status: (p) => statusLabel(p.status),
  })

  return (
    <div className="flex flex-col gap-6">
      <PageTitle>Procurement Dashboard</PageTitle>

      {/* Stats bar */}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatCard title="Open POs" value={kpi('Open POs')?.value ?? '—'} subtitle="Active purchase orders" />
        <StatCard
          title="POs Pending Approval"
          value={kpi('POs Pending Approval')?.value ?? '—'}
          subtitle="Submitted or in review"
          alert={kpi('POs Pending Approval')?.alert}
        />
        <StatCard title="Total Committed (FY)" value={kpi('Total Committed (FY)')?.value ?? '—'} subtitle="Non-cancelled POs" />
        <StatCard title="Open GRs" value={kpi('Open GRs')?.value ?? '—'} subtitle="Awaiting ACK or collection" />
      </div>

      {/* Main content */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Recent POs table */}
        <div className="lg:col-span-7">
          <div className="rounded-xl bg-surface shadow-sm p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-base font-semibold text-fg">Recent Purchase Orders</h2>
              <DashLink to="/po">View all</DashLink>
            </div>
            {recentPos.length === 0 ? (
              <p className="py-8 text-center text-sm text-fg-muted">No purchase orders yet.</p>
            ) : (
              <div className="overflow-x-auto">
                <Table fit>
                  <THead>
                    <Tr>
                      <SortTh label="PO #" sortKey="number" sort={sort} onSort={onSort} className="pb-2 font-medium text-fg-muted" />
                      <SortTh label="Title" sortKey="title" sort={sort} onSort={onSort} className="pb-2 font-medium text-fg-muted" />
                      <SortTh label="Vendor" sortKey="vendor_name" sort={sort} onSort={onSort} className="pb-2 font-medium text-fg-muted" />
                      <SortTh label="Amount" sortKey="total" sort={sort} onSort={onSort} align="right" className="pb-2 font-medium text-fg-muted" />
                      <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} className="pb-2 font-medium text-fg-muted" />
                    </Tr>
                  </THead>
                  <TBody>
                    {recentPos.map((po) => (
                      <Tr key={po.id} className="group hover:bg-surface-subtle">
                        <Td className="pr-3">
                          <Link to={`/po/${po.id}`} className="font-mono text-xs text-primary-600 hover:underline whitespace-nowrap">
                            {po.number}
                          </Link>
                        </Td>
                        <Td className="pr-3 text-fg-secondary"><ClampText>{po.title}</ClampText></Td>
                        <Td className="pr-3 text-fg-muted"><ClampText>{po.vendor_name}</ClampText></Td>
                        <Td align="right" className="pr-3 font-mono text-fg whitespace-nowrap">
                          {formatAmount(Number(po.total), po.currency)}
                        </Td>
                        <Td><StatusBadge status={po.status as DocumentStatus} /></Td>
                      </Tr>
                    ))}
                  </TBody>
                </Table>
              </div>
            )}
          </div>
        </div>

        {/* Quick links */}
        <div className="lg:col-span-5">
          <div className="rounded-xl bg-surface shadow-sm p-5">
            <h2 className="mb-4 text-base font-semibold text-fg">Quick Actions</h2>
            <div className="flex flex-col gap-3">
              {/* DSH-017: only for those who may create a PO (epms.po.write, as the API checks). */}
              {canCreatePo && (
                <Link to="/po/new" className="flex items-center justify-between rounded-lg bg-accent-fill px-4 py-3 text-sm font-semibold text-fg-on-accent-fill hover:bg-accent-fill-hover transition-colors">
                  <span>New Purchase Order</span><ArrowRight aria-hidden className="h-4 w-4 shrink-0" />
                </Link>
              )}
              <Link to="/po" className={cn(cardClass({ inset: true }), 'flex items-center justify-between px-4 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-subtle transition-colors')}>
                <span>View All POs</span><ArrowRight aria-hidden className="h-4 w-4 shrink-0 text-fg-muted" />
              </Link>
              <Link to="/gr" className={cn(cardClass({ inset: true }), 'flex items-center justify-between px-4 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-subtle transition-colors')}>
                <span>Goods Receipts</span><ArrowRight aria-hidden className="h-4 w-4 shrink-0 text-fg-muted" />
              </Link>
              <Link to="/invoices" className={cn(cardClass({ inset: true }), 'flex items-center justify-between px-4 py-3 text-sm font-medium text-fg-secondary hover:bg-surface-subtle transition-colors')}>
                <span>Invoices</span><ArrowRight aria-hidden className="h-4 w-4 shrink-0 text-fg-muted" />
              </Link>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
