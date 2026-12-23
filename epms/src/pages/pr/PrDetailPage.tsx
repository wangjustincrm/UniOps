import { ApprovalButtonIcon } from '@/components/shared/ApprovalButtonIcon'
import { actionRecordedText, recordedAction, recordedNumber, rememberActionRecorded } from '@/lib/actionRecorded'
import { NotFoundState } from '@/components/shared/NotFoundState'
import { useState, useRef, useEffect } from 'react'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { CheckCircle2, XCircle, RotateCcw, MessageSquare, ChevronDown, SearchX } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { StatusBadge, statusLabel } from '@/components/ui/badge'
import { useNotEditableNotice } from '@/hooks/useNotEditable'
import { notEditableText } from '@/lib/notEditable'
import { ApprovalTimeline } from '@/components/pr/ApprovalTimeline'
import { formatAmount, formatDate, formatDateTime, formatQty, cn } from '@/lib/utils'
import type { ApprovalStep, CurrentStep, DocumentStatus, WorkflowNodeDef } from '@/types'
import { useAuthStore } from '@/stores/auth.store'
import { useConfig, useRolePermissions } from '@/hooks/useConfig'
import { usePr, usePrAction, usePrEvents, usePrWorkflowSteps } from '@/hooks/usePrs'
import { useApprovalReminder } from '@/hooks/useApprovalReminder'
import { prService } from '@/services/pr'
import type { ApiEvent } from '@/services/pr'
import { historyLine } from '@/lib/approvalHistory'
import { buildApprovalNodes } from '@/lib/approvalTimeline'
import { useTasks } from '@/hooks/useTasks'
import { holdsApproveTask } from '@/lib/stepHolder'
import { useCloseOnEscape } from '@/hooks/useCloseOnEscape'
import { useBudgetOverview, useFactors } from '@/hooks/useBudget'
import { usePrAttachments, useUploadAttachment, useDeleteAttachment, useRegeneratePrPdf } from '@/hooks/usePrAttachments'
import { prAttachmentService } from '@/services/prAttachments'
import { AttachmentsEditor } from '@/components/shared/AttachmentsEditor'
import { DocumentChainTree } from '@/components/shared/DocumentChainTree'
import { generatePrHtml } from '@/lib/pr-document'
import { downloadPdf } from '@/lib/pdf-utils'
import { useConfirmDialog, docTabTitle, stepOnScreen } from '@uniops/shell'

import { Alert, FormField, Modal, Tabs, TBody, TFoot, THead, Table, Td, Textarea, Th, Tr, MenuItem, DetailHeader, DetailBackButton, DocAction } from '@uniops/shell'
const TYPE_LABELS: Record<number, string> = {
  1: 'Raw Mat./Pack.',
  2: 'Consumables',
  3: 'Spare Parts',
  4: 'Service',
  5: 'Fixed Asset',
  6: 'Project',
}

function buildWorkflowSteps(
  nodes: WorkflowNodeDef[],
  status: string,
  stepIdx: number,
  events: ApiEvent[] = [],
  createdByName?: string | null,
  currentStep?: CurrentStep | null,
): ApprovalStep[] {
  const submitEvent = events.find((e) => e.action === 'submit')

  const created: ApprovalStep = {
    id: 'created',
    role: 'Requester',
    // Prefer the document's creator (always set, incl. imported data); fall back
    // to the submit event's actor for records created before created_by tracking.
    actorName: createdByName ?? submitEvent?.actor_name ?? undefined,
    status: 'completed',
    action: 'Created',
    channel: 'Web',
  }
  // Step states, names, skip reasons and the return / reject marker come from
  // the one reading shared with the PO, Agreement and PA timelines.
  const approvalNodes = buildApprovalNodes({
    nodes, status, stepIdx, events, currentStep,
    doneStatuses: ['approved', 'paid', 'closed'],
    ownerLabel: 'requester',
  })
  return [created, ...approvalNodes]
}

const APPROVABLE_STATUSES: DocumentStatus[] = ['submitted', 'in_review']

// ─── Approval Action Modal ────────────────────────────────────────────────────

type ApprovalAction = 'approve' | 'reject' | 'return'

interface ApprovalModalProps {
  action: ApprovalAction
  prNumber: string
  onConfirm: (comment: string) => void
  onClose: () => void
  // The modal stays mounted until the action resolves, so without this the
  // confirm button is live for the whole request. A second click re-posts the
  // same action: usually a 409 the user reads as a failure, but for 'approve'
  // it can silently consume the NEXT step's task when the same person approves
  // two consecutive steps — two levels passed on one intended click.
  isPending: boolean
  // The refusal of the last attempt, shown in the dialog — it used to stay
  // open with no message at all (ISS-0166).
  error: string | null
}

function ApprovalModal({ action, prNumber, onConfirm, onClose, isPending, error }: ApprovalModalProps) {
  const [comment, setComment] = useState('')
  const needsComment = action !== 'approve'
  const canSubmit = !needsComment || comment.trim().length > 0
  // isPending alone did not stop a quick double-click (PR-20261022-0005 was
  // approved twice, ISS-0079): it reaches the button only after the mutation
  // has notified, a re-render later. `sent` is set inside the click itself, so
  // the second click finds the button already disabled. Re-armed when the
  // request settles — on success the dialog closes, on failure it can retry.
  const sentRef = useRef(false)
  const [sent, setSent] = useState(false)
  useEffect(() => {
    if (!isPending) { sentRef.current = false; setSent(false) }
  }, [isPending])
  const handleConfirmClick = () => {
    if (sentRef.current) return
    sentRef.current = true
    setSent(true)
    onConfirm(comment)
  }

  const config = {
    approve: {
      title: 'Approve Purchase Requisition',
      label: 'Approve',
      icon: <CheckCircle2 className="h-5 w-5 text-success-fg" />,
      bgIcon: 'bg-success-soft',
      variant: 'success' as const,
      commentLabel: 'Comment (optional)',
      placeholder: 'Add an optional comment…',
    },
    reject: {
      title: 'Reject Purchase Requisition',
      label: 'Reject',
      icon: <XCircle className="h-5 w-5 text-danger-fg" />,
      bgIcon: 'bg-danger-soft',
      variant: 'danger' as const,
      commentLabel: 'Reason for rejection *',
      placeholder: 'Explain why this PR is being rejected…',
    },
    return: {
      title: 'Return for Revision',
      label: 'Return',
      icon: <RotateCcw className="h-5 w-5 text-warning-fg" />,
      bgIcon: 'bg-warning-soft',
      variant: 'warning' as const,
      commentLabel: 'Revision instructions *',
      placeholder: 'Describe what needs to be revised…',
    },
  }[action]

  return (
    <Modal
      open
      onClose={onClose}
      busy={isPending || sent}
      // Closed only by its buttons, as before: Escape must not drop what was typed.
      closeOnEscape={false}
      size="sm"
      icon={config.icon}
      title={config.title}
      description={prNumber}
      bodyClassName="flex flex-col gap-4"
      footer={<>
        <Button variant="secondary" size="sm" onClick={onClose}>Cancel</Button>
        <Button variant={config.variant} size="sm" disabled={!canSubmit || isPending || sent} onClick={handleConfirmClick}>
          <ApprovalButtonIcon action={action} />
          {isPending || sent ? 'Working…' : config.label}
        </Button>
      </>}
    >
      <FormField label={config.commentLabel} htmlFor="pr-action-comment">
        <div className="relative">
          <MessageSquare className="absolute left-2.5 top-2.5 h-3.5 w-3.5 text-fg-muted" />
          <Textarea
            id="pr-action-comment"
            rows={3}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder={config.placeholder}
            autoFocus
            className="resize-none pl-8"
          />
        </div>
      </FormField>
      {error && <Alert tone="danger">{error}</Alert>}
    </Modal>
  )
}

// ─── Page ─────────────────────────────────────────────────────────────────────

const TABS = ['Details', 'Attachments', 'History'] as const
type Tab = typeof TABS[number]

export default function PrDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { user } = useAuthStore()
  const { data: config } = useConfig()
  const { data: workflowSteps } = usePrWorkflowSteps(id ?? '')
  const [activeTab, setActiveTab] = useState<Tab>('Details')
  const [pendingAction, setPendingAction] = useState<ApprovalAction | null>(null)
  const [moreOpen, setMoreOpen] = useState(false)
  const moreRef = useRef<HTMLDivElement>(null)
  useCloseOnEscape(moreOpen, () => setMoreOpen(false))

  const { data: pr, isLoading, isError } = usePr(id ?? '')
  // The result of this viewer's approve / return / reject (ISS-0387).
  const [actedMsg, setActedMsg] = useState<string | null>(null)
  // Sent here by an Edit page the PR can no longer use (PRD §3.2.2 Guard).
  const cameFromRefusedEdit = useNotEditableNotice()
  // After a delegate's action the PR may no longer be readable: the tab keeps
  // its number, not the id (ISS-0452).
  const keptNumber = pr ? null : recordedNumber(id)
  useDocTabTitle(docTabTitle('PR', { loading: isLoading, found: !!pr || !!keptNumber, number: pr?.number ?? keptNumber }))
  const { data: events } = usePrEvents(id ?? '')
  const prAction = usePrAction(id ?? '')
  const { reminder, sendReminder } = useApprovalReminder(() => prService.remind(id ?? ''))
  const { data: attachments = [] } = usePrAttachments(id ?? '')
  const uploadAttachment = useUploadAttachment(id ?? '')
  const deleteAttachment = useDeleteAttachment(id ?? '')
  const [downloadError, setDownloadError] = useState<string | null>(null)
  const regeneratePdf = useRegeneratePrPdf(id ?? '')
  const { data: budgetData } = useBudgetOverview()
  const budgetAccount = pr?.budget_code
    ? (budgetData?.accounts ?? []).find((a) => a.code === pr.budget_code)
    : undefined
  // Resolve factor_code/value_code to human names for the Decomposition Factors block.
  const factorsAccountId =
    pr?.factor_combo && budgetAccount?.decomposition_enabled ? budgetAccount.id : null
  const { data: prFactors = [] } = useFactors(factorsAccountId)

  const stepIdx = pr ? (pr.approval_step_idx ?? 0) : 0
  const currentNode = pr && (workflowSteps ?? [])[stepIdx]

  // Task-based approval check: the approval engine assigns tasks to specific users.
  // Checking whether the current user has an active approve_pr task for THIS PR
  // is the only reliable way to determine canApprove — role string comparison
  // alone breaks for routing tokens (gm_or_opm) and multi-role users (PRD §1.2, §3.3.6).
  const { data: myTasks } = useTasks({ is_completed: false })
  // Only the viewer's own task counts — an admin's list holds everyone's
  // (ISS-0156; lib/stepHolder.ts).
  const myRoles = useRolePermissions().data?.roles
  const hasApproveTask = !!pr && !!user && holdsApproveTask(
    myTasks?.items ?? [], pr.id, 'approve_pr', user, myRoles,
  )
  // system_admin bypass per PRD §3.3.6 — admin can act on any submitted/in_review doc.
  const isAdmin = user?.role === 'system_admin'
  // While tasks are still loading, fall back to role comparison so buttons appear
  // immediately without flicker (backend will enforce actual authorization on action).
  const tasksLoaded = myTasks !== undefined
  const roleMatchesStep = !currentNode || user?.role === currentNode.role
  const canApprove =
    !!user &&
    !!pr &&
    APPROVABLE_STATUSES.includes(pr.status as DocumentStatus) &&
    (hasApproveTask || isAdmin || (!tasksLoaded && roleMatchesStep))
  // Edit / Recall to Edit / Withdraw belong to the requester or a System Admin
  // (REJ-004 / REJ-005); the engine refuses everyone else, so don't offer them.
  // (The approver currently holding the PR acts from the approval bar instead.)
  const isRequesterOrAdmin = !!pr && (isAdmin || pr.created_by === user?.id)
  // "The current approver" (PRD 3.2.4) is whoever holds the step — not a
  // System Admin seeing the approval bar through the bypass: admins are never
  // step holders (3.3.5), so gating on canApprove hid Recall from them on
  // every submitted / in-review PR (ISS-0156).
  const isCurrentApprover = hasApproveTask || (!tasksLoaded && !isAdmin && roleMatchesStep)
  // A refused action used to leave the page silent (ISS-0156).
  const [actionError, setActionError] = useState<string | null>(null)
  const confirmDlg = useConfirmDialog()
  const onActionError = (e: unknown) =>
    setActionError(e instanceof Error ? e.message : 'The action could not be completed.')

  const handleConfirm = (action: ApprovalAction, comment: string) => {
    if (!pr) return
    const apiAction = action === 'approve' ? 'approve' : action === 'return' ? 'return' : 'reject'
    setActionError(null)
    prAction.mutate(
      // expected_step: a decision is for the step on screen; once the PR has
      // moved on the server refuses it rather than applying it to the next one.
      { action: apiAction, comment: comment || undefined, expected_step: stepOnScreen(pr) },
      {
        onSuccess: () => {
          setPendingAction(null)
          const msg = actionRecordedText(action, pr.number)
          setActedMsg(msg)
          rememberActionRecorded(pr.id, msg, pr.number)
        },
      }
    )
  }

  const handleDownloadPdf = () => {
    if (!pr) return
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    downloadPdf(generatePrHtml(pr as any, config as any), `${pr.number}_Purchase_Requisition.pdf`)
  }

  if (isLoading) {
    return <div className="flex items-center justify-center py-24 text-sm text-fg-muted">Loading…</div>
  }

  // A delegate may no longer see the PR once their step is done: the refetch
  // fails (or, after a reload, finds nothing). Say the action was recorded
  // instead of "Not Found" or the stale "Awaiting action" (ISS-0387).
  const recordedMsg = actedMsg ?? (!pr ? recordedAction(id) : null)
  if ((!pr || (isError && actedMsg)) && recordedMsg) {
    return (
      <NotFoundState
        title="Action recorded"
        message={<>{recordedMsg} The requisition is no longer open to you: it has left your step.</>}
        backTo="/tasks"
        backLabel="Back to Task Inbox"
      />
    )
  }

  if (!pr) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <SearchX aria-hidden className="mb-4 h-10 w-10 stroke-[1.5] text-fg-faint" />
        <h2 className="text-xl font-semibold text-fg-secondary">PR Not Found</h2>
        <p className="mt-2 text-sm text-fg-muted">
          The purchase requisition you're looking for doesn't exist.
        </p>
        <BackLink to="/pr" className="mt-4">
          <Button variant="secondary">Back to PR List</Button>
        </BackLink>
      </div>
    )
  }

  const approvalSteps = buildWorkflowSteps(
    workflowSteps ?? [],
    pr.status,
    pr.approval_step_idx ?? 0,
    events ?? [],
    pr.created_by_name,
    pr.current_step,
  )
  const hasMaterial = pr.type === 1 || pr.type === 3

  return (
    <div className={cn('flex flex-col gap-6', canApprove && 'pb-16')}>
      {actedMsg && <Alert tone="success">{actedMsg}</Alert>}
      {cameFromRefusedEdit && <Alert tone="warning">{notEditableText('PR', statusLabel(pr.status))}</Alert>}
      {/* Page header */}
      <DetailHeader
        back={
          <BackLink to="/pr">
            <DetailBackButton>Back to PR List</DetailBackButton>
          </BackLink>
        }
        title={pr.number}
        status={<StatusBadge status={pr.status} />}
        subtitle={
          <>
            <p>{pr.title} — {pr.vendor_name || '—'}</p>
            <p className="mt-0.5 text-fg-muted">Submitted {formatDate(pr.submitted_at ?? '')}</p>
          </>
        }
        error={actionError}
        actions={
          <>
            {['draft', 'returned', 'submitted', 'in_review'].includes(pr.status) && !isCurrentApprover && isRequesterOrAdmin && (
              <>
                {['draft', 'returned'].includes(pr.status) ? (
                  <Link to={`/pr/${pr.id}/edit`}>
                    <DocAction action="edit">
                      Edit
                    </DocAction>
                  </Link>
                ) : (
                  <DocAction
                    action="recall"
                    onClick={() => confirmDlg.ask({
                      title: 'Recall PR',
                      subtitle: pr.number,
                      message: `Recall ${pr.number} for editing? It will be moved back to Draft.`,
                      confirmLabel: 'Recall',
                      tone: 'primary',
                      // Closes at once; a refusal shows under the header.
                      onConfirm: () => {
                        setActionError(null)
                        prAction.mutate(
                          { action: 'recall' },
                          { onSuccess: () => navigate(`/pr/${pr.id}/edit`), onError: onActionError }
                        )
                      },
                    })}
                    disabled={prAction.isPending}
                  >
                    Recall to Edit
                  </DocAction>
                )}
                {/* The engine cancels a PR only while draft / returned / submitted
                    (valid_cancel, PRD §3.3.3); on in_review it always refused. */}
                {['draft', 'returned', 'submitted'].includes(pr.status) && (
                <DocAction
                  action="withdraw"
                  onClick={() => confirmDlg.ask({
                    title: 'Withdraw PR',
                    subtitle: pr.number,
                    message: `Withdraw ${pr.number}? This will cancel the PR.`,
                    confirmLabel: 'Withdraw',
                    onConfirm: () => {
                      setActionError(null)
                      prAction.mutate({ action: 'cancel' }, { onError: onActionError })
                    },
                  })}
                  disabled={prAction.isPending}
                >
                  Withdraw
                </DocAction>
                )}
              </>
            )}
            {/* Approver actions moved to fixed bottom bar */}
            {pr.status === 'approved' && !pr.po_id &&
              (user?.role === 'procurement_officer' || user?.role === 'procurement_manager' || user?.role === 'system_admin') && (
              <Link to={`/po/new?prId=${pr.id}`}>
                <DocAction action="create" variant="primary">Create PO</DocAction>
              </Link>
            )}
            {pr.po_id && (
              <Link to={`/po/${pr.po_id}`}>
                <DocAction action="open">View PO: {pr.po_number}</DocAction>
              </Link>
            )}
          </>
        }
      />

      {/* Main content + timeline */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Left: tabs */}
        <div className="lg:col-span-8 flex flex-col gap-4">
          {/* Tab bar */}
          <Tabs items={TABS.map((t) => ({ key: t, label: t }))} value={activeTab} onChange={setActiveTab} />

          {/* Details tab */}
          {activeTab === 'Details' && (
            <div className="rounded-xl bg-surface shadow-sm p-6 flex flex-col gap-6">
              <section>
                <h2 className="text-sm font-semibold text-fg-muted mb-3">Details</h2>
                <dl className="grid grid-cols-1 gap-x-8 gap-y-3 sm:grid-cols-2 text-sm">
                  {([
                    ['Procurement Type', TYPE_LABELS[pr.type] ?? `Type ${pr.type}`],
                    // PRD 3.2.4 lists the created date (ISS-0400).
                    ['Created', formatDate(pr.created_at)],
                    ['Vendor', pr.vendor_name || '—'],
                    ['Department', pr.department_name || '—'],
                    ['Cost Center', pr.cost_center_name || '—'],
                    ['Budget Code', pr.budget_code ? (budgetAccount ? `${pr.budget_code} — ${budgetAccount.name}` : pr.budget_code) : '—'],
                    ...(pr.type === 5 ? [['Fixed Asset ID', pr.fixed_asset_id || '—'] as [string, string]] : []),
                    ...(pr.type === 6 ? [['Project No.', pr.project_code || '—'] as [string, string]] : []),
                    ['Currency', pr.currency ?? 'CAD'],
                    [`Total Amount (${pr.currency ?? 'CAD'})`, formatAmount(pr.amount, pr.currency ?? 'CAD')],
                    // Approvers need to see this purchase is paid in advance;
                    // before ISS-0132 it first showed up on the PO.
                    ...(pr.is_prepaid ? [['Prepayment Required', 'Yes'] as [string, string]] : []),
                    ['Required By Date', formatDate(pr.required_by ?? '')],
                    ...(pr.type === 4 || pr.type === 6
                      ? [['Service/Project Expected Completion Date',
                          formatDate(pr.service_completion_date ?? '')] as [string, string],
                         // owner_name already resolves the NULL-means-requester
                         // fallback server-side, so this row never reads blank
                         // on a PR raised before the field existed.
                         ['Service/Project Owner',
                          pr.owner_name || '—'] as [string, string]]
                      : []),
                    ['Delivery Address', pr.delivery_address || '—'],
                    ['Notes', pr.notes || '—'],
                  ] as [string, string][]).map(([label, value]) => (
                    <div key={label} className="flex flex-col gap-0.5">
                      <dt className="text-xs font-medium text-fg-muted">{label}</dt>
                      {/* pre-wrap: Notes / Delivery Address are typed with line breaks */}
                      <dd className="whitespace-pre-wrap break-words text-fg">{value}</dd>
                    </div>
                  ))}
                </dl>
              </section>

              {/* Decomposition Factors — only when the Budget Account had factors at PR time */}
              {pr.factor_combo && Object.keys(pr.factor_combo).length > 0 && (
                <section>
                  <h2 className="text-sm font-semibold text-fg-muted mb-3">
                    Decomposition Factors
                  </h2>
                  <dl className="grid grid-cols-1 gap-x-8 gap-y-3 sm:grid-cols-3 text-sm">
                    {Object.entries(pr.factor_combo).map(([factorCode, valueCode]) => {
                      const factor = prFactors.find((f) => f.factor_code === factorCode)
                      const value = factor?.values.find((v) => v.value_code === valueCode)
                      const factorLabel = factor?.factor_name ?? factorCode
                      const valueLabel = value
                        ? `${value.value_code} — ${value.value_name}`
                        : valueCode
                      return (
                        <div key={factorCode} className="flex flex-col gap-0.5">
                          <dt className="text-xs font-medium text-fg-muted">{factorLabel}</dt>
                          <dd className="text-fg">{valueLabel}</dd>
                        </div>
                      )
                    })}
                  </dl>
                </section>
              )}

              {/* Over-Budget Justification (OBG-007) — visible to all approvers */}
              {pr.over_budget && (
                <section>
                  <div className="rounded-md border border-warning-line bg-warning-soft px-4 py-3">
                    <h2 className="text-xs font-semibold text-warning-fg mb-1">Over-Budget Justification</h2>
                    <p className="text-sm text-warning-fg whitespace-pre-wrap">
                      {pr.over_budget_justification || <span className="italic text-warning-fg">(no justification provided)</span>}
                    </p>
                  </div>
                </section>
              )}

              {/* Line Items */}
              <section>
                <h2 className="text-sm font-semibold text-fg-muted mb-3">
                  Line Items <span className="normal-case font-normal text-fg-muted">({pr.line_items.length})</span>
                </h2>
                <div className="rounded-lg border border-line overflow-hidden">
                  <div className="overflow-x-auto">
                    <Table>
                      <THead>
                        <Tr>
                          <Th className="w-10">#</Th>
                          <Th>Description</Th>
                          {hasMaterial && (
                            <Th className="w-32">Material ID</Th>
                          )}
                          {/* Always shown for consistency with the Create PR page, which always exposes this input. */}
                          <Th className="w-36">Supplier Item ID</Th>
                          <Th align="right" className="w-20">Qty</Th>
                          <Th className="w-20">Unit</Th>
                          <Th align="right" className="w-32">Unit Price</Th>
                          <Th align="right" className="w-32">Line Total</Th>
                        </Tr>
                      </THead>
                      <TBody>
                        {pr.line_items.map((item, i) => (
                          <Tr
                            key={item.id}
                            className={`border-b border-line-subtle last:border-0 ${i % 2 === 1 ? 'bg-surface-subtle/50' : 'bg-surface'}`}
                          >
                            <Td className="text-xs text-fg-muted">{i + 1}</Td>
                            <Td className="text-fg">{item.description}</Td>
                            {hasMaterial && (
                              <Td className="font-mono text-xs text-fg-secondary">{item.material_id || '—'}</Td>
                            )}
                            <Td className="font-mono text-xs text-fg-secondary">{item.supplier_item_id || '—'}</Td>
                            <Td align="right" className="font-mono text-fg">{formatQty(item.qty)}</Td>
                            <Td className="text-fg-muted">{item.unit}</Td>
                            <Td align="right" className="amount text-fg">{formatAmount(item.unit_price, pr.currency ?? 'CAD')}</Td>
                            <Td align="right" className="amount font-semibold text-fg">{formatAmount(item.line_total, pr.currency ?? 'CAD')}</Td>
                          </Tr>
                        ))}
                      </TBody>
                      <TFoot>
                        <Tr className="border-t-2 bg-surface-subtle">
                          <Td align="right"
                            colSpan={6 + (hasMaterial ? 1 : 0)}
                            className="text-xs font-semibold text-fg-muted"
                          >
                            Total ({pr.currency ?? 'CAD'})
                          </Td>
                          <Td align="right" className="amount text-base font-semibold text-fg">
                            {formatAmount(pr.amount, pr.currency ?? 'CAD')}
                          </Td>
                        </Tr>
                      </TFoot>
                    </Table>
                  </div>
                </div>
              </section>
            </div>
          )}

          {/* Attachments tab */}
          {activeTab === 'Attachments' && (
            <div className="rounded-xl bg-surface shadow-sm p-6">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-sm font-semibold text-fg-muted">
                  Attachments
                </h2>
                {pr.status === 'approved' && (
                  <Button variant="secondary" size="sm"
                    type="button"
                    onClick={() => regeneratePdf.mutate()}
                    disabled={regeneratePdf.isPending}
                   
                    title="Generate the approved-PR PDF and attach it (replaces the existing one)"
                  >
                    <RotateCcw className={`h-3.5 w-3.5 ${regeneratePdf.isPending ? 'animate-spin' : ''}`} />
                    {regeneratePdf.isPending ? 'Generating…' : 'Regenerate PDF'}
                  </Button>
                )}
              </div>
              {downloadError && (
                <div className="mb-3 rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">
                  {downloadError}
                </div>
              )}
              <AttachmentsEditor
                inputId="pr-detail-file-upload"
                attachments={attachments}
                isUploading={uploadAttachment.isPending}
                isDeleting={deleteAttachment.isPending}
                onUpload={(file) => uploadAttachment.mutateAsync(file)}
                onDelete={(attId) => deleteAttachment.mutateAsync(attId)}
                onDownload={(att) => {
                  setDownloadError(null)
                  prAttachmentService.download(id!, att.id, att.filename).catch(() => {
                    setDownloadError(`Could not download "${att.filename}". Please try again or contact IT if it persists.`)
                  })
                }}
              />
            </div>
          )}

          {/* History tab */}
          {activeTab === 'History' && (
            <div className="rounded-xl bg-surface shadow-sm p-6">
              <h2 className="text-sm font-semibold text-fg-muted mb-4">
                Audit History
              </h2>
              {events && events.length > 0 ? (
                <ul className="flex flex-col gap-3">
                  {events.map((ev) => {
                    const line = historyLine(ev, workflowSteps)
                    return (
                      <li key={ev.id} className="flex gap-3 text-sm">
                        {/* Date and time, as the PRD's "timestamp" (ISS-0400). */}
                        <span className="text-xs text-fg-muted whitespace-nowrap pt-0.5">{formatDateTime(ev.created_at)}</span>
                        <div>
                          <span className="font-medium text-fg capitalize">{line.action}</span>
                          <span className="text-fg-muted ml-1">{line.role}</span>
                          {line.actorName && <span className="text-fg-muted ml-1">— {line.actorName}</span>}
                          {line.note && <p className="text-fg-muted text-xs mt-0.5 italic">{line.note}</p>}
                        </div>
                      </li>
                    )
                  })}
                </ul>
              ) : (
                <div className="text-sm text-fg-muted text-center py-8">No history yet</div>
              )}
            </div>
          )}
        </div>

        {/* Right: approval timeline */}
        <div className="lg:col-span-4">
          <div className="rounded-xl bg-surface shadow-sm p-5 sticky top-6">
            <h2 className="text-sm font-semibold text-fg-muted mb-4">
              Approval Timeline
            </h2>
            <ApprovalTimeline
              steps={approvalSteps}
              // Only offered while the PR is genuinely sitting on an approver.
              // The timeline marks step 0 "current" for a draft too, so without
              // this the link would appear on drafts and always answer 409.
              onSendReminder={
                APPROVABLE_STATUSES.includes(pr.status as DocumentStatus) ? sendReminder : undefined
              }
              reminder={reminder}
            />

            {/* Approver actions moved to fixed bottom bar */}

            {/* Document Chain */}
            <DocumentChainTree currentType="pr" id={pr.id} />
          </div>
        </div>
      </div>

      {/* Fixed bottom approver action bar */}
      {canApprove && (
        <div className="fixed bottom-0 left-60 right-0 z-10 bg-surface border-t border-line px-6 py-3 flex items-center justify-between shadow-up max-md:left-0">
          <p className="text-sm text-fg-muted">
            Reviewing <span className="font-medium text-fg">{pr?.number}</span>
          </p>
          <div className="flex items-center gap-2">
            <div className="relative" ref={moreRef}>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setMoreOpen((v) => !v)}
                className="gap-1"
              >
                More <ChevronDown className="h-3.5 w-3.5" />
              </Button>
              {moreOpen && (
                <div className="absolute right-0 bottom-full mb-1 w-44 rounded-lg border border-line bg-surface py-1 shadow-lg z-20">
                  <MenuItem tone="warning"
                    onClick={() => { setPendingAction('return'); setMoreOpen(false) }}
                   
                  >
                    <RotateCcw className="h-4 w-4" /> Return for Revision
                  </MenuItem>
                  <MenuItem tone="danger"
                    onClick={() => { setPendingAction('reject'); setMoreOpen(false) }}
                   
                  >
                    <XCircle className="h-4 w-4" /> Reject
                  </MenuItem>
                </div>
              )}
            </div>
            <Button variant="success"
              onClick={() => setPendingAction('approve')}
             
            >
              <CheckCircle2 className="h-4 w-4" /> Approve
            </Button>
          </div>
        </div>
      )}

      {confirmDlg.dialog}

      {/* Approval action modal */}
      {pendingAction && (
        <ApprovalModal
          action={pendingAction}
          prNumber={pr.number}
          onConfirm={(comment) => handleConfirm(pendingAction, comment)}
          onClose={() => { setPendingAction(null); prAction.reset() }}
          isPending={prAction.isPending}
          error={prAction.error instanceof Error ? prAction.error.message : null}
        />
      )}
    </div>
  )
}
