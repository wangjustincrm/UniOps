/** VMS home dashboard (PRD §6.5.5 / §2.5.2 VMS-AU-016). */
import { Link } from 'react-router-dom'
import { SortTh, useSort, sortParams, TBody, THead, Table, Td, Tr, Card as ShellCard, ClampText, TableScroll, cardClass, buttonVariants } from '@uniops/shell'
import {
  UserCheck, CalendarCheck, CalendarRange, AlertTriangle, ArrowRight,
  ShieldCheck, FileWarning, MoonStar, Inbox, Plus,
} from 'lucide-react'
import {
  useComplianceMetrics, useDashboardOverview, useMyVmsTasks, useVisits,
  type Visit,
} from '@/services/api'
import { StatusBadge, AccessAreaBadge } from '@/components/StatusBadge'
import { displayTimeZone, formatDate, formatDateTime, localToday } from '@/lib/utils'
import type { VisitSortKey } from './VisitListPage'
import { cn } from '@/lib/utils'

export default function DashboardPage() {
  const overview = useDashboardOverview()
  const compliance = useComplianceMetrics()
  const myTasks = useMyVmsTasks()
  const today = localToday()
  // Server-sorted: only the first 50 of today's visits are fetched.
  const [sort, onSort] = useSort<VisitSortKey>(null)
  const todayVisits = useVisits({
    date_from: today, date_to: today, page_size: 50, ...sortParams(sort),
  })

  // The banner counts every open VMS task, so only call them approvals when
  // they all are — HR / Janitor / Host tasks are confirmations and check-outs.
  const tasks = myTasks.data ?? []
  const approvals = tasks.filter((t) => t.type === 'approve_vms_visit').length
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`
  const nudge = approvals === tasks.length
    ? { title: `${plural(approvals, 'visit')} waiting on your approval`, detail: 'Review and approve, return, or reject.' }
    : {
        title: `${plural(tasks.length, 'VMS task')} waiting on you`,
        detail: approvals > 0
          ? `${plural(approvals, 'approval')}, plus confirmations / check-outs — open your Task Inbox.`
          : 'Training / PPE confirmations and check-outs — open your Task Inbox.',
      }

  return (
    <div>
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-fg">Dashboard</h1>
          <p className="mt-1 text-sm text-fg-muted">
            {new Date().toLocaleDateString('en-CA', { weekday: 'long', timeZone: displayTimeZone() })}, {formatDate(new Date())}
          </p>
        </div>
        {/* Shared primary-button look (filled accent, ISS-0302); still a Link,
            so middle-click opens a new browser tab. */}
        <Link to="/new" className={buttonVariants()}>
          <Plus aria-hidden className="h-4 w-4" />
          New Visit
        </Link>
      </div>

      {/* Pending-approvals nudge — only when I have visit tasks waiting on me. */}
      {!myTasks.isLoading && (myTasks.data?.length ?? 0) > 0 && (
        <Link
          to="/tasks"
          className="mt-4 flex items-center justify-between gap-3 rounded-lg border border-primary-200 bg-primary-50/60 px-4 py-3 transition-shadow hover:shadow-md"
        >
          <div className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-md bg-primary-100 text-primary-700">
              <Inbox className="h-5 w-5" />
            </span>
            <div>
              <p className="text-sm font-semibold text-primary-700">{nudge.title}</p>
              <p className="text-xs text-primary-700/80">{nudge.detail}</p>
            </div>
          </div>
          <ArrowRight className="h-4 w-4 text-primary-700/60" />
        </Link>
      )}

      {/* Cards */}
      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card
          icon={<UserCheck className="h-5 w-5" />}
          label="On-site now"
          value={overview.data?.on_site_count}
          loading={overview.isLoading}
          accent="bg-success-soft text-success-fg"
          link="/active"
        />
        <Card
          icon={<CalendarCheck className="h-5 w-5" />}
          label="Today’s visits"
          value={overview.data?.today_count}
          loading={overview.isLoading}
          accent="bg-primary-50 text-primary-700"
          link="/"
        />
        <Card
          icon={<CalendarRange className="h-5 w-5" />}
          label="Past 7 days"
          value={overview.data?.week_count}
          loading={overview.isLoading}
          accent="bg-surface-sunken text-fg-secondary"
          link="/all"
        />
        <Card
          icon={<AlertTriangle className="h-5 w-5" />}
          label="Overdue"
          value={overview.data?.overdue_count}
          loading={overview.isLoading}
          accent="bg-warning-soft text-warning-fg"
          highlight={!!overview.data?.overdue_count}
        />
      </div>

      {/* Compliance metrics (PRD §6.5.5) */}
      <div className="mt-6">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">
            Compliance — this month
          </h2>
          <Link
            to="/reports"
            className="inline-flex items-center gap-1 text-xs text-primary-700 hover:underline"
          >
            Reports
            <ArrowRight className="h-3 w-3" />
          </Link>
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Card
            icon={<ShieldCheck className="h-5 w-5" />}
            label="GMP/Lab visits"
            value={compliance.data?.gmp_visits_this_month}
            loading={compliance.isLoading}
            accent="bg-primary-50 text-primary-700"
          />
          <Card
            icon={<ShieldCheck className="h-5 w-5" />}
            label="Health pass rate"
            value={
              compliance.data?.gmp_pass_rate == null
                ? undefined
                : Math.round(compliance.data.gmp_pass_rate * 100)
            }
            suffix={compliance.data?.gmp_pass_rate == null ? undefined : '%'}
            fallback="n/a"
            loading={compliance.isLoading}
            accent="bg-success-soft text-success-fg"
          />
          <Card
            icon={<FileWarning className="h-5 w-5" />}
            label="Unreturned badges"
            value={compliance.data?.unreturned_badges}
            loading={compliance.isLoading}
            accent="bg-warning-soft text-warning-fg"
            highlight={!!compliance.data?.unreturned_badges}
          />
          <Card
            icon={<MoonStar className="h-5 w-5" />}
            label="After-hours today"
            value={compliance.data?.after_hours_visits_today}
            loading={compliance.isLoading}
            accent="bg-surface-sunken text-fg-secondary"
          />
        </div>
      </div>

      {/* Today's table */}
      <div className="mt-8">
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">Today’s Appointments</h2>
          <Link to="/all" className="inline-flex items-center gap-1 text-xs text-primary-700 hover:underline">
            All visits
            <ArrowRight className="h-3 w-3" />
          </Link>
        </div>

        <ShellCard inset className="overflow-hidden">
          <TableScroll scroll="x" bare>
          <Table density="compact" fit className="min-w-full divide-y divide-line">
            <THead>
              <Tr>
                <SortTh label="Visit" sortKey="visitor" sort={sort} onSort={onSort} className="py-2.5" />
                <SortTh label="Planned arrival" sortKey="planned_arrival" sort={sort} onSort={onSort} className="py-2.5 hidden md:table-cell" />
                <SortTh label="Area" sortKey="access_area" sort={sort} onSort={onSort} className="py-2.5" />
                <SortTh label="Status" sortKey="status" sort={sort} onSort={onSort} className="py-2.5" />
              </Tr>
            </THead>
            <TBody className="text-sm">
              {todayVisits.isLoading && (
                <Tr><Td align="center" colSpan={4} className="text-fg-muted">Loading…</Td></Tr>
              )}
              {!todayVisits.isLoading && (todayVisits.data?.items.length ?? 0) === 0 && (
                <Tr>
                  <Td align="center" colSpan={4} className="text-fg-muted">
                    No visits scheduled for today.
                  </Td>
                </Tr>
              )}
              {todayVisits.data?.items.map((v: Visit) => (
                <Tr key={v.id} className="hover:bg-primary-50/30">
                  <Td>
                    <Link to={`/${v.id}`} className="text-primary-700 hover:underline">
                      <ClampText>
                        {v.visitor
                          ? `${v.visitor.first_name} ${v.visitor.last_name}`
                          : `Visit #${v.id.slice(0, 8)}`}
                      </ClampText>
                    </Link>
                    {v.visitor?.company_name && (
                      <ClampText className="text-xs text-fg-muted">{v.visitor.company_name}</ClampText>
                    )}
                  </Td>
                  <Td className="hidden md:table-cell text-fg-secondary whitespace-nowrap">
                    {formatDateTime(v.planned_arrival)}
                  </Td>
                  <Td>
                    <AccessAreaBadge area={v.access_area} />
                  </Td>
                  <Td>
                    <StatusBadge status={v.status} />
                  </Td>
                </Tr>
              ))}
            </TBody>
          </Table>
          </TableScroll>
          {/* Summary widget, not a list: it shows the first 50 of today's
              visits; the full paged list lives on Today's Visits. */}
          {(todayVisits.data?.total ?? 0) > (todayVisits.data?.items.length ?? 0) && (
            <div className="border-t border-line-subtle px-4 py-2.5 text-xs text-fg-muted">
              Showing {todayVisits.data?.items.length} of {todayVisits.data?.total} visits today ·{' '}
              <Link to="/" className="text-primary-700 hover:underline">View all</Link>
            </div>
          )}
        </ShellCard>
      </div>
    </div>
  )
}

// ── Bits ────────────────────────────────────────────────────────────────────-

function Card({
  icon, label, value, loading, accent, link, highlight, suffix, fallback,
}: {
  icon: React.ReactNode
  label: string
  value: number | undefined
  loading: boolean
  accent: string
  link?: string
  highlight?: boolean
  suffix?: string
  fallback?: string
}) {
  const inner = (
    <div className={
      cn(cardClass({ inset: true }), 'p-4 transition-shadow',
        link && 'cursor-pointer hover:shadow-md',
        highlight ? 'border-warning-line ring-1 ring-warning-line' : 'border-line')
    }>
      <div className="flex items-center justify-between">
        <span className={'inline-flex h-8 w-8 items-center justify-center rounded-md ' + accent}>
          {icon}
        </span>
        {link && <ArrowRight className="h-4 w-4 text-fg-faint" />}
      </div>
      <p className="mt-3 text-xs font-semibold text-fg-muted">
        {label}
      </p>
      <p className="mt-1 text-3xl font-semibold text-fg tabular-nums">
        {loading
          ? '–'
          : value === undefined
            ? (fallback ?? '0')
            : `${value}${suffix ?? ''}`}
      </p>
    </div>
  )
  return link ? <Link to={link}>{inner}</Link> : inner
}
