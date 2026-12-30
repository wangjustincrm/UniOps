/** VMS Task Inbox — pending VMS tasks for the current user.
 *
 * Source is epms-api `/api/v1/tasks` (same source as Portal's unified inbox)
 * filtered to VMS document types: `vms_visit` (approval), `vms_train` (HR
 * training confirmation), `vms_ppe` (Janitor PPE confirmation). Each
 * doc_type deeplinks to the page that lets the assignee actually do the
 * thing.
 */
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Inbox, ArrowRight, Clock, ShieldCheck, HardHat, UserCheck, ChevronDown, ChevronRight } from 'lucide-react'
import { useMyVmsTasks } from '@/services/api'
import { formatAgo } from '@/lib/utils'
import { groupTasks } from '@/lib/groupTasks'
import { vmsRoleLabel } from '@/lib/vmsRoles'

import { PageTitle, PageDescription, Badge, Button, Card, cardClass, labelOf } from '@uniops/shell'
import { cn } from '@/lib/utils'
function taskHref(docType: string, docId: string): string {
  if (docType === 'vms_train' || docType === 'vms_ppe') {
    return `/visitor/${docId}/compliance`
  }
  // vms_visit (and any future doc_type) → visit detail page
  return `/${docId}`
}

function taskIcon(docType: string) {
  if (docType === 'vms_train') return <ShieldCheck className="h-4 w-4 text-warning-fg" />
  if (docType === 'vms_ppe')   return <HardHat     className="h-4 w-4 text-warning-fg" />
  return <UserCheck className="h-4 w-4 text-primary-700" />
}

// Fixed display order + labels for VMS task groups (keyed by document_type).
const VMS_GROUP_ORDER = ['vms_visit', 'vms_train', 'vms_ppe']
const VMS_GROUP_LABELS: Record<string, string> = {
  // 这一组按 document_type 归类,除审批外还装着 check_out_visitor /
  // prepare_ppe(vms-api/app/services/visit_tasks.py),所以不能再叫
  // "Visit Approvals"。
  vms_visit: 'Visits',
  vms_train: 'Training Confirmations',
  vms_ppe:   'PPE Confirmations',
}

export default function TaskInboxPage() {
  const { data, isLoading } = useMyVmsTasks()
  const tasks = data ?? []
  // Group headers collapse, as in the EPMS Task Inbox (EPMS.md "group headers
  // collapse"; Cassie 30/11: same behaviour in the VMS inbox).
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const toggleGroup = (key: string) =>
    setCollapsed((s) => {
      const next = new Set(s)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  const groups = groupTasks(
    tasks,
    (t) => t.document_type,
    (k) => labelOf(VMS_GROUP_LABELS, k),
    VMS_GROUP_ORDER,
  )

  return (
    <div>
      <div className="flex items-start justify-between">
        <div>
          <PageTitle>Task Inbox</PageTitle>
          <PageDescription>
            Visit approvals + training / PPE confirmations waiting on you.
            Same list as the Portal task inbox.
          </PageDescription>
        </div>
      </div>

      <div className="mt-6">
        {isLoading && (
          <Card inset className="overflow-hidden">
            <p className="px-4 py-6 text-center text-sm text-fg-muted">Loading…</p>
          </Card>
        )}

        {!isLoading && tasks.length === 0 && (
          <Card inset className="overflow-hidden">
            <div className="flex flex-col items-center px-4 py-16 text-center text-sm text-fg-muted">
              <Inbox className="h-8 w-8" />
              <p className="mt-2">All caught up — no pending visit approvals.</p>
            </div>
          </Card>
        )}

        {!isLoading && tasks.length > 0 && (
          <div className="flex flex-col gap-6">
            {groups.map((group) => {
              const isCollapsed = collapsed.has(group.key)
              return (
              <section key={group.key}>
                <Button
                  variant="subtle"
                  size="sm"
                  onClick={() => toggleGroup(group.key)}
                  aria-expanded={!isCollapsed}
                  className="-ml-2 mb-2 gap-2 px-2"
                >
                  {isCollapsed
                    ? <ChevronRight className="h-4 w-4 text-fg-muted" />
                    : <ChevronDown className="h-4 w-4 text-fg-muted" />}
                  <h3 className="text-sm font-semibold text-fg-secondary">{group.label}</h3>
                  <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-surface-sunken px-1.5 text-2xs font-semibold text-fg-muted">
                    {group.items.length}
                  </span>
                </Button>
                {!isCollapsed && (
                <ul className={cn(cardClass({ inset: true }), 'divide-y divide-line-subtle overflow-hidden')}>
                  {group.items.map((t) => (
                    <li key={t.id}>
                      <Link
                        to={taskHref(t.document_type, t.document_id)}
                        className="flex items-center justify-between gap-4 px-4 py-3 transition-colors hover:bg-primary-50/30"
                      >
                        <div className="flex min-w-0 items-start gap-3">
                          <span className="mt-0.5 shrink-0">{taskIcon(t.document_type)}</span>
                          <div className="min-w-0">
                            <p className="truncate text-sm font-medium text-fg">
                              {t.title || `Visit ${t.document_number}`}
                            </p>
                            <p className="mt-0.5 flex items-center gap-3 text-xs text-fg-muted">
                              <span>{vmsRoleLabel(t.assigned_role)}</span>
                              <span className="inline-flex items-center gap-1">
                                <Clock className="h-3 w-3" />
                                {formatAgo(t.created_at)}
                              </span>
                              {t.priority === 'urgent' && (
                                <Badge variant="danger" size="sm">
                                  URGENT
                                </Badge>
                              )}
                            </p>
                          </div>
                        </div>
                        <ArrowRight className="h-4 w-4 shrink-0 text-fg-faint" />
                      </Link>
                    </li>
                  ))}
                </ul>
                )}
              </section>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
