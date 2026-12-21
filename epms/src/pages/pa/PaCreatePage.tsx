import { useState, useEffect, useMemo, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'
import { FreightPaCreate } from './FreightPaCreate'
import { DirectPaCreate } from './DirectPaCreate'
import { Checkbox, ChoiceCard, FileInput, Input, Select, TBody, THead, Table, Td, Textarea, Th, Tr, useReplaceTab, Badge, Card, errorText } from '@uniops/shell'
import { epmsRoutes } from '@/app/routes'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, AlertTriangle, CreditCard, Info, Package, FileText, CircleDot, Upload, X } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { StatusBadge } from '@/components/ui/badge'
import { cn, formatAmount, formatBytes, formatDate, formatQty } from '@/lib/utils'
import { invoiceStatusCfg } from '@/lib/invoiceStatus'
import { useCreatePa, usePas, usePasForPos, usePa } from '@/hooks/usePas'
import { paService } from '@/services/pa'
import { paAttachmentService } from '@/services/paAttachments'
import { ATTACHMENT_RULE, partitionUploads } from '@/lib/uploadLimits'
import { usePos } from '@/hooks/usePos'
import { useAuthStore } from '@/stores/auth.store'
import { useInvoices, useInvoicesForPos } from '@/hooks/useInvoices'
import { useGrsForPos } from '@/hooks/useGrs'
import { useAgreement } from '@/hooks/useAgreements'
import { useConfig, useRolePermissions } from '@/hooks/useConfig'
import { rememberSubmitFailure } from '@/lib/submitFailure'
import { isPaRequesterScoped, poOffersNewPa, scopedRequesterMayPay } from '@/lib/paCreateScope'
import type { ApiPo } from '@/services/po'
import type { ApiInvoice } from '@/services/invoices'
import type { DocumentStatus } from '@/types'
import { DueWindowNotice } from './DueWindowNotice'
import { UnmatchedInvoiceNotice } from './UnmatchedInvoiceNotice'
import { OverInvoiceNotice } from './OverInvoiceNotice'
import { DerivedPaLinesTable } from './DerivedPaLinesTable'
import { derivePaLines, derivedLinesTotal, invoiceOwnLines } from '@/lib/paLinesFromInvoices'
import { dueWindowViolation, earliestDueGroup, PA_INVOICE_DUE_WINDOW_DAYS } from './invoiceDueWindow'
import { invoiceClaims } from './invoiceClaims'
import { defaultPrepaymentApplied, isAppliedAbovePrepaid, isSettlementOverpaid } from './settlementApplied'

// Invoice multi-select list — shared by the PO route (the PO's invoices) and
// the agreement route (matched-but-unpaid invoices only). Both routes hand it
// only the invoices this payment could settle: one already claimed by another
// live PA is left out entirely, with a line underneath saying which PA has it.
// Which agreement invoices are safe to tick FOR the operator. A house-account
// invoice is payable only once it carries evidence — the receipts it covers, or
// an explicit no-evidence settlement (epms-api pa.py::_assert_agreement_invoices
// rejects anything else with a 422). Only the receipt-backed ones are
// pre-ticked: settling without evidence is the exception channel and stays a
// deliberate act, and an invoice with neither would have been submitted straight
// into that 422. recurring / milestone invoices have no receipt concept at all,
// so nothing changes for them.
function isPreselectableAgreementInvoice(inv: ApiInvoice): boolean {
  // recurring: an invoice that never claimed a scheduled period is refused by
  // the same gate (pa.py rejects "not linked to a billing period"). It is
  // fixable — the invoice page offers the assignment — but until it is, this
  // invoice cannot be paid and must not be proposed for payment.
  if (inv.agreement_type === 'recurring') return !!inv.schedule_id
  if (inv.agreement_type !== 'house_account') return true
  return (inv.receipt_ids?.length ?? 0) > 0
}

// AGR-061: a house-account invoice with neither receipts attached nor an
// explicit no-evidence settlement cannot be paid — the server refuses the PA
// with a 422. It stays in the picker, greyed out with the reason, rather than
// being tickable into that refusal (ISS-0134).
function lacksReceiptEvidence(inv: ApiInvoice): boolean {
  return inv.agreement_type === 'house_account'
    && (inv.receipt_ids?.length ?? 0) === 0 && !inv.legacy_settlement
}

// Says why a row is (or isn't) pre-ticked. Without it the new default reads as
// an arbitrary subset — the operator sees some boxes ticked and no reason for
// the others, which is how "the system missed one" starts.
function ReceiptEvidenceBadge({ invoice }: { invoice: ApiInvoice }) {
  if (invoice.agreement_type === 'recurring') {
    // Only worth a badge when it is the thing standing in the way — a period
    // that IS linked needs no announcement.
    return invoice.schedule_id
      ? null
      : <Badge variant="danger" size="sm" className="shrink-0">No billing period</Badge>
  }
  if (invoice.agreement_type !== 'house_account') return null
  const n = invoice.receipt_ids?.length ?? 0
  if (n > 0) {
    return <Badge variant="success" size="sm" className="shrink-0">{n} receipt{n === 1 ? '' : 's'}</Badge>
  }
  if (invoice.legacy_settlement) {
    return <Badge variant="warning" size="sm" className="shrink-0">Settled without receipts</Badge>
  }
  return <Badge variant="danger" size="sm" className="shrink-0">No receipt evidence yet</Badge>
}

// Only invoices this payment could actually settle reach here — one already
// claimed by another live PA is filtered out by the caller. The one exception
// is a house-account invoice still waiting for receipt evidence: it is shown
// greyed out and cannot be ticked (lacksReceiptEvidence).
function InvoiceSelectList({
  invoices, selectedIds, onToggle, enforceDueWindow,
}: {
  invoices: ApiInvoice[]
  selectedIds: Set<string>
  onToggle: (id: string) => void
  // PO route only — agreement PAs are exempt from the due-date window.
  enforceDueWindow: boolean
}) {
  return (
    <div className="flex flex-col gap-1.5">
    <div className="rounded-lg border border-line divide-y divide-line-subtle">
      {invoices.map((inv) => {
        const blocked = lacksReceiptEvidence(inv)
        return (
          <label
            key={inv.id}
            title={blocked ? 'No receipt evidence yet — attach its receipts (or settle without receipt evidence) on the invoice first.' : undefined}
            className={cn(
              'flex items-center gap-3 px-4 py-3 transition-colors',
              blocked ? 'cursor-not-allowed opacity-60' : 'cursor-pointer hover:bg-primary-50',
              selectedIds.has(inv.id) && 'bg-primary-50'
            )}
          >
            <Checkbox
             
              checked={selectedIds.has(inv.id)}
              onChange={() => onToggle(inv.id)}
              disabled={blocked && !selectedIds.has(inv.id)}
             
            />
            <div className="flex-1 min-w-0">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 min-w-0">
                  <span className="font-mono text-xs font-semibold text-primary-700">{inv.internal_ref}</span>
                  <ReceiptEvidenceBadge invoice={inv} />
                </div>
                <span className="font-mono text-xs font-semibold text-fg">{formatAmount(inv.total_amount, inv.currency)}</span>
              </div>
              <div className="text-xs text-fg-muted mt-0.5">
                #{inv.vendor_invoice_number} · {formatDate(inv.invoice_date)} · Due {formatDate(inv.due_date)} · <span>{invoiceStatusCfg(inv.status).label}</span>
              </div>
              <div className="flex items-center gap-3 mt-1 text-2xs text-fg-muted">
                <span>Pre-tax <span className="font-mono text-fg-secondary">{formatAmount(inv.amount, inv.currency)}</span></span>
                <span className="text-fg-faint">·</span>
                <span>Tax <span className="font-mono text-fg-secondary">{formatAmount(inv.tax_amount, inv.currency)}</span></span>
              </div>
            </div>
          </label>
        )
      })}
    </div>
    {enforceDueWindow && <DueWindowNotice invoices={invoices.filter((inv) => selectedIds.has(inv.id))} />}
    {enforceDueWindow && <UnmatchedInvoiceNotice invoices={invoices.filter((inv) => selectedIds.has(inv.id))} />}
    </div>
  )
}

/** /pa/new: a Freight payment (?source=freight) and a Direct PA
 *  (?source=direct) are their own forms; everything else — PO, settlement,
 *  agreement — is the PO-family form below. Separate component types, so
 *  switching the query on a kept-alive tab remounts cleanly instead of
 *  changing the hook order. */
export default function PaCreatePage() {
  const [searchParams] = useSearchParams()
  if (searchParams.get('source') === 'freight') {
    return <FreightPaCreate preselectInvoiceId={searchParams.get('invoice')} />
  }
  if (searchParams.get('source') === 'direct') {
    return <DirectPaCreate preselectInvoiceId={searchParams.get('invoice')} />
  }
  return <PoPaCreate />
}

function PoPaCreate() {
  const replaceTab = useReplaceTab(epmsRoutes)
  const queryClient = useQueryClient()
  const [searchParams] = useSearchParams()
  const createPa = useCreatePa()
  const { user } = useAuthStore()
  const { data: posData, isLoading: posLoading } = usePos()
  const allPos = posData?.items ?? []
  // 从 Prepayment 详情页「Settle」进入：加载来源预付以预填并锁定上下文
  const settleFromId = searchParams.get('settleFrom') ?? ''
  const lockedFromSettle = Boolean(settleFromId)
  const { data: sourcePrepay } = usePa(settleFromId)

  // ── Agreement mode ──────────────────────────────────────────────────────────
  // Deep-linked from the agreement detail page or an agreement-matched invoice:
  // ?agreement_id=<agreement>. No PO, no GR, no receipt gate/override on this
  // route — the agreement is the authorization and the linked invoice(s) are
  // the only evidence of real spend (Phase 1A has no pickup receipts).
  const agreementIdFromUrl = searchParams.get('agreement_id') ?? ''
  const isAgreementMode = Boolean(agreementIdFromUrl)
  const { data: agreement, isError: agreementLoadError } = useAgreement(agreementIdFromUrl)

  // ── Step 1 — PO selection ──────────────────────────────────────────────────
  // A Task Inbox "Create PA" task deep-links ?poId=<po>. Pre-select that PO and
  // present it as already chosen (with a Change affordance) so the user isn't
  // asked to pick it again. Settle mode (?settleFrom=) keeps its own locked PO.
  const poIdFromUrl = searchParams.get('poId') ?? ''
  const [poSearch, setPoSearch]         = useState('')
  // One payment may settle several POs of the same vendor. The list is ordered
  // and its FIRST entry is the primary PO — the one the backend mirrors onto
  // the PA header, and the one every single-PO affordance below still keys off
  // (payment type, the Settle deep-link, the "Change PO" card).
  const [selectedPoIds, setSelectedPoIds] = useState<string[]>(poIdFromUrl ? [poIdFromUrl] : [])
  const selectedPoId = selectedPoIds[0] ?? ''
  // A stable identity for the whole selection — effects that must re-run when
  // the SET changes (and not merely when React hands back a new array) key off
  // this rather than the array itself.
  const poSelectionKey = selectedPoIds.join(',')
  const isMultiPo = selectedPoIds.length > 1
  const [changingPo, setChangingPo]     = useState(false)
  const fromTask = Boolean(poIdFromUrl) && !lockedFromSettle
  // Tracks the PO selection we've already applied matched-invoice/GR defaults
  // for, so the auto-selection runs once per selection and never re-checks
  // boxes the user cleared.
  const autoSelectedForPoRef = useRef<string | null>(null)
  // Same idea for agreement mode (no GR side-effect there — there is never a GR).
  const autoSelectedForAgreementRef = useRef<string | null>(null)

  // ── Step 2 — Link invoices / GRs + type + PO lines ───────────────────────
  const [selectedInvoiceIds, setSelectedInvoiceIds] = useState<Set<string>>(new Set())
  const [selectedLineIds, setSelectedLineIds]       = useState<Set<string>>(new Set())
  const [selectedGrIds, setSelectedGrIds]           = useState<Set<string>>(new Set())
  const [paType, setPaType]                         = useState<'regular' | 'prepayment' | 'settlement' | 'balance'>('regular')
  const [prepaymentPct, setPrepaymentPct]           = useState('50')
  const [expectedSettlement, setExpectedSettlement] = useState('')
  // The date box lets a 5-digit year through (03/01/22026); the server then
  // answered with its parser's text and the field name (ISS-0251).
  const settlementDateInvalid = expectedSettlement !== '' && !/^\d{4}-\d{2}-\d{2}$/.test(expectedSettlement)
  const [prepaymentPaId, setPrepaymentPaId]         = useState('')

  // ── Step 3 — Charge breakdown & details ───────────────────────────────────
  const [title, setTitle]               = useState('')
  const [subtotal, setSubtotal]         = useState('')
  const [taxAmount, setTaxAmount]       = useState('')
  const [taxManuallyEdited, setTaxManuallyEdited] = useState(false)
  const [shippingAmount, setShipping]   = useState('')
  const [otherCharges, setOther]        = useState('')
  const [otherChargesNote, setOtherNote]= useState('')
  const [prepaymentApplied, setPrepaymentApplied] = useState('')
  // Typed by the user — the default below then stops following the final value.
  const [appliedEdited, setAppliedEdited] = useState(false)
  const [notes, setNotes]               = useState('')
  // ISS-0231 (PRD §3.15.2): files picked before the PA exists, uploaded once it
  // has an id; and whether the click was Save as Draft or Submit.
  const [attachments, setAttachments]   = useState<File[]>([])
  const [attachmentError, setAttachmentError] = useState<string | null>(null)
  const saveModeRef = useRef<'submit' | 'draft'>('submit')
  const [submitted, setSubmitted]       = useState(false)
  const [receiptOverride, setReceiptOverride]             = useState(false)
  const [receiptOverrideReason, setReceiptOverrideReason] = useState('')

  // ── Derived ────────────────────────────────────────────────────────────────
  const myAuthz = useRolePermissions().data
  const perms = myAuthz?.permissions
  // A plain requester may only pay against POs linked to a PR they raised,
  // unless they also hold a role that pays on someone else's behalf (§3.15.2;
  // the rule and its exceptions live in lib/paCreateScope, shared with PA
  // Detail's Settle). Privileged roles keep full visibility.
  const requesterScoped = isPaRequesterScoped(user?.role, myAuthz?.roles)
  const eligiblePos = allPos.filter((p) =>
    ['approved', 'issued', 'partially_received', 'fully_received', 'closed', 'nc_milk'].includes(p.status) &&
    poOffersNewPa(p) &&
    (!requesterScoped || scopedRequesterMayPay(p, user?.id, myAuthz?.roles))
  )

  const filteredPos = eligiblePos.filter((p) =>
    !poSearch ||
    p.number.toLowerCase().includes(poSearch.toLowerCase()) ||
    p.vendor_name.toLowerCase().includes(poSearch.toLowerCase()) ||
    p.title.toLowerCase().includes(poSearch.toLowerCase())
  )


  // Prefer the eligible-list match; fall back to the full PO set so a pre-selected
  // PO (e.g. via Settle deep-link) still resolves even if outside the choosable list.
  const resolvePo = (id: string): ApiPo | undefined =>
    eligiblePos.find((p) => p.id === id) ?? allPos.find((p) => p.id === id)
  // Every PO on this payment, in selection order. Filtered rather than mapped so
  // an id whose PO has not loaded yet simply is not there (instead of a hole
  // that every consumer would have to null-check).
  const selectedPos: ApiPo[] = selectedPoIds
    .map(resolvePo)
    .filter((p): p is ApiPo => p !== undefined)
  const selectedPo: ApiPo | undefined = resolvePo(selectedPoId)

  // Why a PO cannot join the current selection — null means it can. The backend
  // refuses all three (epms-api pa.py::_assert_pos_coherent); saying so on the
  // row itself is the difference between "some rows are greyed out" and a 422
  // after the operator has filled in the whole form.
  const poJoinBlockedReason = (po: ApiPo): string | null => {
    const anchor = selectedPos[0]
    if (!anchor || anchor.id === po.id) return null
    if (po.vendor_id !== anchor.vendor_id) return 'Different vendor'
    if ((po.currency ?? 'CAD') !== (anchor.currency ?? 'CAD')) return 'Different currency'
    // Prepayment / settlement / balance are raised against a single order, so
    // while one of those types is chosen no second PO may join.
    if (paType !== 'regular') return 'Single PO only for this payment type'
    return null
  }

  // A payment spanning departments is allowed — a vendor's one invoice covers
  // whatever it covers — but it is approved differently, and the operator has
  // to be told before they submit rather than discover it on the timeline.
  const spannedDepartments = new Set(selectedPos.map((p) => p.pr_department_id ?? 'none'))
  const isCrossDepartment = spannedDepartments.size > 1

  const togglePo = (id: string) => {
    setSelectedPoIds((prev) => (
      prev.includes(id) ? prev.filter((p) => p !== id) : [...prev, id]
    ))
  }

  // The agreement route is single-document by nature; only the PO route fans out.
  const { data: agreementInvoicesData } = useInvoices(
    isAgreementMode ? { agreement_id: agreementIdFromUrl } : undefined,
    isAgreementMode,
  )
  const poInvoices = useInvoicesForPos(selectedPoIds, !isAgreementMode)
  // GRs never exist on the agreement route — skip the fetch entirely there.
  const poGrsQuery = useGrsForPos(selectedPoIds, !isAgreementMode)
  const poPasQuery = usePasForPos(selectedPoIds, !isAgreementMode)
  // Kept under the old names so the effects below still read as "wait until the
  // lists for this selection have resolved" — undefined until every PO's query
  // has landed, exactly as a single useQuery's `data` behaved.
  // Memoised: the effects below list these as dependencies and the GR effect
  // sets state, so a fresh wrapper object each render re-ran it on every
  // render — an endless render loop for as long as New PA was open, which
  // starved every router navigation (sidebar links changed the URL but not
  // the page) until the tab was closed (ISS-0097).
  const invoicesData = useMemo(() => (isAgreementMode
    ? agreementInvoicesData
    : (poInvoices.items === undefined ? undefined : { items: poInvoices.items })),
  [isAgreementMode, agreementInvoicesData, poInvoices.items])
  const grsData = useMemo(() => (poGrsQuery.items === undefined ? undefined : { items: poGrsQuery.items }), [poGrsQuery.items])
  const poActivePas = useMemo(() => (poPasQuery.items === undefined ? undefined : { items: poPasQuery.items }), [poPasQuery.items])
  // GET /pa has no agreement_id filter — narrow server-side via `search` on the
  // agreement number (matches PaymentApplication.agreement_number ilike), then
  // re-filter client-side on the real agreement_id column below.
  const { data: agreementActivePas } = usePas(
    agreement ? { search: agreement.number } : undefined,
    isAgreementMode && Boolean(agreement),
  )
  const docInvoices = invoicesData?.items ?? []
  // "Matched-but-unpaid" invoices for the agreement route's invoice picker.
  const agreementInvoiceCandidates = docInvoices.filter((inv) => inv.status === 'matched')

  // Receipt gate — a non-prepayment PA normally requires a matched invoice backed
  // by a goods receipt. Finance-authorized users can override with a reason.
  // The agreement route has no goods receipt, ever (Phase 1A has no pickup
  // receipts) — the matched invoice(s) required below are the only evidence, so
  // this gate and its override never apply there.
  // A settlement pays the rest of an invoice its prepayment already paid part
  // of, so a partially paid one counts there (PA-012, ISS-0383; same as epms-api pa.py).
  const hasThreeWay = docInvoices.some(
    (inv) => (inv.status === 'matched' || (paType === 'settlement' && inv.status === 'partially_paid'))
      && (!!inv.gr_id || (inv.gr_ids?.length ?? 0) > 0),
  )
  const isPrepayment = paType === 'prepayment'
  const canOverride = user?.role === 'system_admin' || !!perms?.pa_override_receipt
  // Admin → Collection Config "Collection Confirmation Required" (ISS-0146):
  // the server also refuses a physical PO whose goods nothing has collected —
  // the same rule as epms-api crud/po.py po_collection_cleared (physical types
  // 1/2/3/5; a GR collected / confirmed / discrepancy, or a received quantity),
  // and the same receipt override. Said here as soon as the PO is chosen
  // instead of only after Submit (ISS-0188).
  const collectionGateOn = !!useConfig().data?.collection_config?.collection_gate_enabled
  const uncollectedPos = (!isAgreementMode && !isPrepayment && collectionGateOn && grsData !== undefined)
    ? selectedPos.filter((p) =>
        [1, 2, 3, 5].includes(p.type)
        && !grsData.items.some((g) => g.po_id === p.id && ['collected', 'confirmed', 'discrepancy'].includes(g.status))
        && !p.line_items.some((l) => Number(l.received_qty) > 0))
    : []
  // Only once a PO is chosen and its invoices have loaded: with nothing picked
  // yet the warning and its override showed on an empty form (ISS-0241).
  const receiptBlocked = !isAgreementMode && !isPrepayment && selectedPos.length > 0 && invoicesData !== undefined
    && (!hasThreeWay || uncollectedPos.length > 0)
  // Which of the two the warning names — the server reports "no receipt" first.
  const blockedByCollection = receiptBlocked && hasThreeWay
  const receiptOverrideMissing = receiptBlocked && (!canOverride || !receiptOverride || !receiptOverrideReason.trim())

  // settlement/balance「Original Prepayment PA」下拉数据源:本 PO 下未作废的预付 PA
  // (PO-only — agreement mode only ever creates pa_type='regular')
  const linkablePrepayments = (poActivePas?.items ?? []).filter(
    (p) => p.pa_type === 'prepayment' && !['cancelled', 'rejected'].includes(p.status)
  )
  // A PO may be prepaid in stages (e.g. 30% on order, 70% before shipment); the
  // vendor cap bounds the SUM of the stages (backend _assert_prepayment_cap).
  const priorPrepaidPct = linkablePrepayments.reduce((sum, p) => sum + Number(p.prepayment_pct ?? 0), 0)

  // Invoices already claimed by an active PA (not cancelled/rejected) — on this
  // PO in PO mode, or on this agreement in agreement mode.
  const agreementPaItems = (agreementActivePas?.items ?? []).filter(
    (pa) => pa.agreement_id === agreementIdFromUrl
  )
  // invoice id → the PA number that already claims it. A map rather than a set
  // because the invoice is HIDDEN from the picker below rather than shown
  // greyed out, and an invoice that silently is not there is a hunt: the note
  // that replaces the row has to be able to say where it went.
  const claimedByPaNumber = invoiceClaims(
    isAgreementMode ? agreementPaItems : (poActivePas?.items ?? []), paType)
  const lockedInvoiceIds = new Set<string>(claimedByPaNumber.keys())

  // "Claimed" describes a fact about the invoice, not about this form: another
  // live PA settles it, so this one must not, and offering it — even disabled —
  // is offering something that can never be ticked.
  const claimedLabel = (invoices: ApiInvoice[]) => {
    const claimed = invoices.filter((inv) => lockedInvoiceIds.has(inv.id))
    if (claimed.length === 0) return null
    const pas = [...new Set(claimed.map((inv) => claimedByPaNumber.get(inv.id)!))].sort()
    return `${claimed.length} invoice${claimed.length === 1 ? ' is' : 's are'} already on ${pas.join(', ')} and cannot be paid twice.`
  }
  // What the pickers actually offer. hasThreeWay below deliberately still reads
  // the FULL list: the receipt gate asks what evidence the PO carries, which
  // does not change because another payment got to the invoice first.
  const selectablePoInvoices = docInvoices.filter((inv) => !lockedInvoiceIds.has(inv.id))
  const selectableAgreementInvoices = agreementInvoiceCandidates.filter(
    (inv) => !lockedInvoiceIds.has(inv.id)
  )
  const poGrs = (grsData?.items ?? []).filter((g) => g.status !== 'cancelled')

  // Auto-subtotal from selected PO lines — across every PO on the payment.
  const selectedPoLines = selectedPos.flatMap((p) =>
    p.line_items.filter((l) => selectedLineIds.has(l.id))
  )
  const autoSubtotal = selectedPoLines.reduce((s, l) => s + Number(l.line_total), 0)

  // ISS-0133: a prepayment's pre-tax amount is the % of the whole PO's pre-tax
  // total — computed, not typed (the server recomputes it on save,
  // api/v1/pa.py::_prepayment_amounts). Tax is pre-filled with the same share
  // of the PO's tax and stays editable, like freight, as on any PA.
  const prepayPctNum = parseFloat(prepaymentPct) || 0
  const prepayBase   = Number(selectedPo?.subtotal ?? 0)
  const prepayPretax = Math.round(prepayBase * prepayPctNum) / 100
  const prepayTax    = prepayBase > 0
    ? Math.round(prepayPretax * Number(selectedPo?.tax_amount ?? 0) / prepayBase * 100) / 100
    : Math.round(prepayPretax * Number(selectedPo?.tax_rate ?? 0) * 100) / 100

  // Selected-invoice aggregates. The PA pays these invoices, so their real
  // pre-tax/tax are the source of truth for the charge breakdown — a PO whose
  // snapshotted tax_rate is 0/null (e.g. a freight vendor set up without a rate)
  // would otherwise auto-fill 0 tax even when the matched invoice carries HST.
  const selectedInvoices  = docInvoices.filter((inv) => selectedInvoiceIds.has(inv.id))
  const hasLinkedInvoices = selectedInvoices.length > 0
  const invoiceSubtotal   = selectedInvoices.reduce((s, inv) => s + Number(inv.amount), 0)
  const invoiceTax        = selectedInvoices.reduce((s, inv) => s + Number(inv.tax_amount), 0)
  // Invoices matched line by line decide the PA's lines (and, for an invoice
  // split across POs, this PA's share of it); the PO line picker only remains
  // for invoices matched against the PO total. The server re-derives on save.
  // Agreement PA: the invoices' own lines (ISS-0109). Preview only; the
  // server builds the same lines on save (crud/pa_lines.py::invoice_lines).
  const agreementLines = isAgreementMode ? invoiceOwnLines(selectedInvoices) : null
  const derivedLines = isAgreementMode ? null : derivePaLines(
    selectedInvoices, selectedPos.map((p) => p.id),
    new Map(selectedPos.flatMap((p) => p.line_items.map((l) => [l.id, l] as const))),
  )

  // Per-line received qty (sum across all GRs for this PO)
  const receivedQtyByPoLineId: Record<string, number> = {}
  for (const gr of poGrs) {
    for (const line of gr.line_items) {
      receivedQtyByPoLineId[line.po_line_id] = (receivedQtyByPoLineId[line.po_line_id] ?? 0) + Number(line.qty_received)
    }
  }

  // Computed total
  const subtotalNum  = parseFloat(subtotal)  || 0
  const taxNum       = parseFloat(taxAmount) || 0
  // Tax is required (the label says so): an empty field used to be read as 0
  // and let the PA through without the invoice's tax (ISS-0136 follow-up).
  const taxMissing   = taxAmount.trim() === ''
  const shippingNum  = parseFloat(shippingAmount) || 0
  const otherNum     = parseFloat(otherCharges) || 0
  const appliedNum   = parseFloat(prepaymentApplied) || 0
  const grossTotal   = subtotalNum + taxNum + shippingNum + otherNum
  const isSettlementType = paType === 'settlement'

  // The prepayment PA this settlement reconciles — from the manual dropdown or the
  // Settle deep-link source. Its payment_amount is the true ceiling for how much
  // prepayment can be applied (you can't apply more than was actually prepaid).
  const selectedPrepaymentPa =
    linkablePrepayments.find((p) => p.id === prepaymentPaId) ??
    (sourcePrepay?.id === prepaymentPaId ? sourcePrepay : undefined)
  // One settlement reconciles every stage: the referenced prepayment plus every
  // other PAID, still-pending prepayment on the PO (backend
  // settlement_prepayment_pool). Its total is the ceiling for what can be applied.
  const settlementPool = selectedPrepaymentPa
    ? [selectedPrepaymentPa, ...linkablePrepayments.filter((p) =>
        p.id !== selectedPrepaymentPa.id && p.status === 'processed' && p.settlement_status === 'pending')]
    : []
  // A stage still in draft/approval would be paid after the settlement and never
  // reconciled — the backend refuses the settlement until it is paid or cancelled.
  const unpaidStages = selectedPrepaymentPa
    ? linkablePrepayments.filter((p) => p.id !== selectedPrepaymentPa.id && p.status !== 'processed')
    : []
  const prepaidAmount = settlementPool.reduce((sum, p) => sum + Number(p.payment_amount ?? 0), 0)
  // PP-012: no more than was actually prepaid may be applied. Refused here, with
  // the limit shown under the field — the amount sent is the amount on screen
  // (ISS-0430: it used to be lowered quietly on submit).
  const appliedAbovePrepaid = isSettlementType && settlementPool.length > 0
    && isAppliedAbovePrepaid(appliedNum, prepaidAmount)
  // Net payable = 全额 − 预付抵扣(余款);非 settlement 类型即全额
  const netPayable   = isSettlementType ? Math.max(grossTotal - appliedNum, 0) : grossTotal
  // Overpaid = more was prepaid than the final value (PP-013) — the applied
  // amount itself is capped at the final value, so it is not the test.
  const isOverpaid   = isSettlementType && isSettlementOverpaid(prepaidAmount, grossTotal)
  // net==0 settlement = pure reconciliation: no cash, no bank, no standard approval
  const isReconcileOnly  = isSettlementType && grossTotal > 0 && netPayable === 0

  // Tax follows the document being paid — the PO snapshotted its rate/code from
  // Finance Tax Settings (mdm-api) for the PO route; the agreement carries its
  // own tax_code/tax_rate for the agreement route (same mdm-api origin, set at
  // agreement creation). Falls back to 13% only when neither has a rate recorded.
  // Multi-PO: the primary PO's snapshot is the one used. All POs share a vendor
  // and a currency, so in practice they share a tax code too; when they do not,
  // the invoice-driven auto-fill below overrides the rate anyway and the
  // operator can still edit the tax by hand.
  const paTaxRate = isAgreementMode
    ? (agreement?.tax_rate != null ? Number(agreement.tax_rate) : 0.13)
    : (selectedPo ? Number(selectedPo.tax_rate) : 0.13)
  const paTaxCode = isAgreementMode ? (agreement?.tax_code ?? null) : (selectedPo?.tax_code ?? null)
  // Currency for every amount on this form — the PO's currency in PO mode, the
  // agreement's in agreement mode.
  const formCurrency = isAgreementMode ? (agreement?.currency ?? 'CAD') : (selectedPo?.currency ?? 'CAD')
  const contextSelected = isAgreementMode ? Boolean(agreement) : Boolean(selectedPo)
  // Consumed / Not-to-Exceed for the agreement summary card — both arrive as
  // JSON strings, Number()-coerced here before any arithmetic/comparison. This
  // ceiling only warns; it is never checked in validation/handleSubmit below.
  const agreementConsumed = agreement ? Number(agreement.consumed_amount) : 0
  const agreementCeiling = agreement?.not_to_exceed ? Number(agreement.not_to_exceed) : null
  const agreementOverCeiling = agreementCeiling !== null && agreementConsumed > agreementCeiling

  // Reset when PO changes. Skipped in Settle mode — there the source-prepayment
  // effect below owns PO/type/prepayment prefill and the PO is locked.
  //
  // Gated on the PO having actually loaded, and applied once per PO. Keyed on
  // selectedPoId alone it ran on the very first render of a Task Inbox deep
  // link (?poId=…), while the PO list was still in flight: `po` was undefined,
  // so a prepaid PO's PA silently defaulted to 'regular'. Waiting costs
  // nothing on a manual pick — there the PO is by definition already listed —
  // and the ref keeps a background refetch of the list from wiping amounts the
  // user has since typed.
  const resetForPoRef = useRef<string | null>(null)
  useEffect(() => {
    if (lockedFromSettle || isAgreementMode) return
    const po = allPos.find((p) => p.id === selectedPoId)
    if (selectedPoId && !po) return
    if (resetForPoRef.current === poSelectionKey) return
    resetForPoRef.current = poSelectionKey
    autoSelectedForPoRef.current = null
    setSelectedInvoiceIds(new Set())
    setSelectedGrIds(new Set())
    setSelectedLineIds(new Set())
    // Payment type follows the PRIMARY PO's prepayment flag — and a payment
    // covering more than one order can only ever be a regular one (prepayment,
    // settlement and balance are defined against a single order).
    setPaType(selectedPoIds.length > 1 ? 'regular' : (po?.is_prepaid ? 'prepayment' : 'regular'))
    setPrepaymentPct('50')
    setExpectedSettlement('')
    setPrepaymentPaId('')
    setPrepaymentApplied('')
    setAppliedEdited(false)
    setTitle('')
    setSubtotal('')
    setTaxAmount('')
    setTaxManuallyEdited(false)
    setShipping('')
    setOther('')
    setOtherNote('')
  }, [poSelectionKey, posData]) // eslint-disable-line react-hooks/exhaustive-deps

  // Settle 模式:来源预付加载后锁定并预填 PO / 类型 / Original Prepayment PA / 抵扣额
  useEffect(() => {
    if (!sourcePrepay) return
    // Settling a prepayment is always single-PO — the prepayment itself was.
    setSelectedPoIds(sourcePrepay.po_id ? [sourcePrepay.po_id] : [])
    setPaType('settlement')
    setPrepaymentPaId(sourcePrepay.id)
    setPrepaymentApplied(String(sourcePrepay.payment_amount ?? ''))
  }, [sourcePrepay?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Prefill "Prepayment applied" with the whole pool — with staged prepayments
  // that is the sum of every stage, not the one picked — capped at the final
  // value: when more was prepaid than invoiced, the whole pool would make the
  // net negative and the form refused its own number (ISS-0237). Capped, the
  // net is 0 and the server sends the overpaid settlement to Finance BP
  // (PP-013). Follows the final value as invoices are ticked, until the user
  // types an amount; a new pool fills it again.
  const poolKey = settlementPool.map((p) => p.id).join(',')
  const prefilledPoolRef = useRef('')
  useEffect(() => {
    if (!isSettlementType || !poolKey) return
    const newPool = prefilledPoolRef.current !== poolKey
    if (!newPool && appliedEdited) return
    prefilledPoolRef.current = poolKey
    if (newPool) setAppliedEdited(false)
    setPrepaymentApplied(defaultPrepaymentApplied(prepaidAmount, grossTotal).toFixed(2))
  }, [isSettlementType, poolKey, grossTotal]) // eslint-disable-line react-hooks/exhaustive-deps

  // Pre-select the PO's matched invoices (and the GRs they were matched against)
  // once their data has loaded. Matched invoices are the ones ready to pay, so
  // defaulting them in saves the user re-checking what the 3-way match already
  // confirmed. Runs once per PO (guarded by the ref) so manual de-selection sticks.
  //
  // `posData` is a dependency because the reset above waits for the PO list and
  // clears the ref and the ticks. Opened from a PO page or a Create PA task
  // (?poId=), this PO's invoices / GRs / PAs land long before the whole PO list,
  // so the ticks were made first, then wiped by the reset, and none of the
  // inputs below changed again to put them back (ISS-0136). Picking the PO by
  // hand worked because the list was already there.
  useEffect(() => {
    if (!selectedPoId) return
    if (autoSelectedForPoRef.current === poSelectionKey) return
    // Wait until every list query for this PO has resolved.
    if (invoicesData === undefined || grsData === undefined || poActivePas === undefined) return

    const matchedInvoices = docInvoices.filter(
      (inv) => inv.status === 'matched' && !lockedInvoiceIds.has(inv.id)
    )

    autoSelectedForPoRef.current = poSelectionKey
    if (matchedInvoices.length > 0) setSelectedInvoiceIds(new Set(earliestDueGroup(matchedInvoices).map((i) => i.id)))
    // The receipts are NOT chosen here — they follow the invoice selection in
    // the effect below, which covers this first fill and every later change
    // with one rule instead of two.
  }, [poSelectionKey, invoicesData, grsData, poActivePas, posData]) // eslint-disable-line react-hooks/exhaustive-deps

  // Goods receipts follow the invoices. An invoice is matched against the
  // receipts it covers before it can be paid, so "which goods did this payment
  // cover" is not an independent question — the ticked invoices already answer
  // it. Deriving it on every change (rather than pre-filling once) means
  // unticking an invoice also releases the receipts it brought in.
  //
  // Only an invoice change re-runs this, so a receipt the operator adds or
  // removes by hand stands until they touch the invoice selection again: this
  // is a default recomputed at each change, not a standing invariant that
  // would make a manual correction impossible to keep.
  useEffect(() => {
    if (isAgreementMode) return   // the agreement route has no GR concept
    const fromInvoices = new Set<string>()
    for (const inv of docInvoices) {
      if (!selectedInvoiceIds.has(inv.id)) continue
      if (inv.gr_ids?.length) inv.gr_ids.forEach((id) => fromInvoices.add(id))
      else if (inv.gr_id) fromInvoices.add(inv.gr_id)
    }
    // Intersect with the PO's live GRs so a cancelled receipt never comes back.
    setSelectedGrIds(new Set(poGrs.filter((g) => fromInvoices.has(g.id)).map((g) => g.id)))
  }, [selectedInvoiceIds, invoicesData, grsData]) // eslint-disable-line react-hooks/exhaustive-deps

  // Agreement mode's equivalent: pre-select the agreement's matched-but-unpaid
  // invoices (status 'matched', not already claimed by another open PA on this
  // agreement) THAT ARE ACTUALLY READY TO PAY. No GR side-effect — there is
  // never a GR on this route.
  //
  // The readiness half is isPreselectableAgreementInvoice: this used to tick
  // every matched invoice on the agreement, including house-account ones with
  // no receipt attached — which the backend then refuses (422), and which is
  // exactly the wrong default anyway. Ticking an invoice here proposes paying
  // it; proposing payment for something with no evidence behind it is a
  // decision, not a default.
  useEffect(() => {
    if (!isAgreementMode || !agreementIdFromUrl) return
    if (autoSelectedForAgreementRef.current === agreementIdFromUrl) return
    if (invoicesData === undefined || agreementActivePas === undefined) return

    const matchedInvoices = docInvoices.filter(
      (inv) => inv.status === 'matched' && !lockedInvoiceIds.has(inv.id) && isPreselectableAgreementInvoice(inv)
    )
    autoSelectedForAgreementRef.current = agreementIdFromUrl
    if (matchedInvoices.length > 0) setSelectedInvoiceIds(new Set(matchedInvoices.map((i) => i.id)))
  }, [isAgreementMode, agreementIdFromUrl, invoicesData, agreementActivePas]) // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-fill title when a PO or agreement is selected (if not yet typed).
  // Also depends on selectedPo?.id / agreement?.id so it re-runs when React
  // Query data loads after navigating here via ?poId= / ?agreement_id=.
  useEffect(() => {
    if (title) return
    if (!isAgreementMode && selectedPo) {
      // Name every PO being settled: the title is what the approver, the
      // remittance advice and the PA list all show, and "one of three POs" is
      // not what this payment is.
      const numbers = selectedPos.map((p) => p.number).join(', ')
      setTitle(`Payment — ${selectedPo.vendor_name} ${numbers || selectedPo.number}`)
    } else if (isAgreementMode && agreement) {
      setTitle(`Payment — ${agreement.vendor_name} ${agreement.number}`)
    }
  }, [isAgreementMode, poSelectionKey, selectedPo?.id, selectedPos.length, agreement?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-fill pre-tax: prefer the linked invoices' real pre-tax; fall back to the
  // selected PO lines when the PA links no invoice (GR-only / manual payment).
  // A prepayment's pre-tax is its % of the PO (above), never anything else.
  useEffect(() => {
    if (isPrepayment) {
      setSubtotal(prepayPretax > 0 ? prepayPretax.toFixed(2) : '')
      return
    }
    const auto = !hasLinkedInvoices ? autoSubtotal
      : derivedLines ? derivedLinesTotal(derivedLines) : invoiceSubtotal
    if (auto > 0) {
      setSubtotal(String(Number(auto.toFixed(2))))
    } else if (isAgreementMode) {
      // An agreement PA has no PO lines to fall back to: with every invoice
      // unticked there is nothing to pay, not the last invoice's amount
      // (ISS-0113).
      setSubtotal('')
    }
  }, [isPrepayment, prepayPretax, hasLinkedInvoices, invoiceSubtotal, autoSubtotal, derivedLines ? derivedLinesTotal(derivedLines) : null]) // eslint-disable-line react-hooks/exhaustive-deps

  // Auto-fill tax. When invoices are linked, use their real tax — authoritative
  // and survives a PO whose snapshotted tax_rate is 0/null. Otherwise fall back
  // to the PO's tax rate × pre-tax for CAD. Skipped once the user edits tax.
  //
  // `taxCleared` is a dependency so the fill runs again after the reset above
  // wipes the field. That reset waits for the PO list; arriving from the PO
  // page or a task, the invoices are already cached, so the tax was filled
  // first, then wiped, and the pre-tax amount and the invoice ticks were put
  // back in the same pass — none of the other inputs changed, the fill never
  // re-ran, and the PA showed Tax empty with the invoice ticked (ISS-0136).
  const taxCleared = taxAmount === ''
  useEffect(() => {
    if (taxManuallyEdited) return
    if (isPrepayment) {
      setTaxAmount(prepayPretax > 0 ? prepayTax.toFixed(2) : '')
      return
    }
    if (hasLinkedInvoices) {
      setTaxAmount(invoiceTax.toFixed(2))
    } else if (formCurrency === 'CAD' && subtotalNum > 0) {
      setTaxAmount((subtotalNum * paTaxRate).toFixed(2))
    } else {
      setTaxAmount('')
    }
  }, [isPrepayment, prepayPretax, prepayTax, hasLinkedInvoices, invoiceTax, subtotalNum, formCurrency, paTaxRate, taxManuallyEdited, taxCleared]) // eslint-disable-line react-hooks/exhaustive-deps

  // Validation
  const errors: string[] = []
  if (submitted) {
    if (isAgreementMode) {
      if (!agreement) errors.push('Agreement not found')
      if (agreement && selectedInvoiceIds.size === 0)
        errors.push('Select at least one invoice matched to this agreement')
      if (!title.trim()) errors.push('PA Title is required')
      if (subtotalNum <= 0) errors.push('Pre-tax amount must be greater than zero')
      if (taxNum < 0) errors.push('Tax amount cannot be negative')
      if (taxMissing) errors.push('Tax amount is required — enter 0 if there is no tax')
      if (netPayable <= 0) errors.push('Total payment amount must be greater than zero')
    } else {
      if (!selectedPo)     errors.push('Please select at least one PO')
      // Belt and braces for the row-level gating above: a selection can also go
      // incoherent when the payment type is switched to prepayment after two
      // POs were ticked.
      if (isMultiPo && paType !== 'regular')
        errors.push('Only a regular payment can cover several purchase orders')
      if (selectedPos.some((p) => p.vendor_id !== selectedPos[0].vendor_id))
        errors.push('All selected POs must belong to the same vendor')
      if (selectedPos.some((p) => (p.currency ?? 'CAD') !== (selectedPos[0].currency ?? 'CAD')))
        errors.push('All selected POs must share the same currency')

      // Every invoice is matched to its PO and its GR before it can be paid, so
      // a PA that identifies nothing to settle should not exist. An empty link
      // is exactly what leaves the invoice open in AP after the cash has gone,
      // blocks the remittance advice as 'missing_invoice_no' with no screen
      // able to lift it (a PA is editable only in draft/returned), and leaves
      // the invoice unclaimed so a second PA can pay it all over again.
      // Prepayments are the one exemption: they are paid before the vendor has
      // invoiced anything, so there is nothing to link yet.
      if (paType !== 'prepayment' && selectedInvoiceIds.size === 0)
        errors.push(
          docInvoices.length === 0
            ? 'No invoice on the selected PO(s) yet — a payment must settle an invoice. Upload and match the invoice first.'
            : 'Select the invoice(s) this payment settles',
        )
      if (dueWindowViolation(selectedInvoices))
        errors.push(`Selected invoices must fall due within ${PA_INVOICE_DUE_WINDOW_DAYS} days of each other`)
      if (!title.trim())   errors.push('PA Title is required')
      if (subtotalNum <= 0) errors.push('Pre-tax amount must be greater than zero')
      if (taxNum < 0)      errors.push('Tax amount cannot be negative')
      if (taxMissing)      errors.push('Tax amount is required — enter 0 if there is no tax')
      if (paType === 'prepayment' && (!prepaymentPct || parseFloat(prepaymentPct) <= 0 || parseFloat(prepaymentPct) > 100))
        errors.push('Prepayment percentage must be between 1 and 100')
      else if (paType === 'prepayment' && priorPrepaidPct + parseFloat(prepaymentPct) > 100)
        errors.push(`Prepayment percentage cannot exceed ${100 - priorPrepaidPct}% — ${priorPrepaidPct}% of this PO is already prepaid`)
      if (paType === 'prepayment' && !expectedSettlement)
          errors.push('Expected settlement date is required for prepayment')
      if (paType === 'prepayment' && settlementDateInvalid)
        errors.push('Expected Settlement Date is not a valid date')
      if (isSettlementType && !prepaymentPaId)
        errors.push('Original Prepayment PA is required')
      if (isSettlementType && unpaidStages.length > 0)
        errors.push(`Prepayment ${unpaidStages.map((p) => p.pa_number).join(', ')} is not paid yet — wait until it is paid, or cancel it, before settling`)
      // A settlement may net to zero (fully covered by the prepayment — pure
      // reconciliation). Only non-settlement PAs require a positive amount; the
      // invoice value itself is already guarded by the pre-tax check above.
      if (!isSettlementType && netPayable <= 0)
        errors.push('Total payment amount must be greater than zero')
      if (isSettlementType && appliedNum > grossTotal + 0.01)
        errors.push('Prepayment applied cannot exceed the invoice total')
      if (appliedAbovePrepaid)
        errors.push(`Prepayment applied cannot exceed the amount prepaid on this PO (${formatAmount(prepaidAmount, formCurrency)})`)
      if (receiptOverrideMissing)
        errors.push(
          blockedByCollection
            ? (canOverride
              ? 'Check the override box and provide a reason to proceed before the goods are collected'
              : `The goods for ${uncollectedPos.map((p) => p.number).join(', ')} have not been collected yet — the requester records the collection on the goods receipt`)
            : canOverride
              ? 'Check the override box and provide a reason to proceed without a goods receipt'
              : 'No goods receipt linked to a matched invoice — create a Goods Receipt first',
        )
    }
  }

  const shownErrors = createPa.isError
    ? [...errors, errorText(createPa.error, 'Failed to create payment application', (e) => e instanceof Error)]
    : errors

  // Drives the red styling on the invoice block — same condition the validation
  // above pushes an error for, kept in one place so they can never disagree.
  const invoiceRequiredMissing =
    submitted && !isAgreementMode && paType !== 'prepayment' && selectedInvoiceIds.size === 0

  const toggleInvoice = (id: string) => {
    setSelectedInvoiceIds((prev) => {
      const n = new Set(prev)
      if (n.has(id)) n.delete(id); else n.add(id)
      return n
    })
  }

  const toggleGr = (id: string) => {
    setSelectedGrIds((prev) => {
      const n = new Set(prev)
      if (n.has(id)) n.delete(id); else n.add(id)
      return n
    })
  }

  const toggleLine = (id: string) => {
    setSelectedLineIds((prev) => {
      const n = new Set(prev)
      if (n.has(id)) n.delete(id); else n.add(id)
      return n
    })
  }

  // Everything that happens AFTER POST /pa returns 201. Split out because the
  // failure mode it handles bit a real user: the PA is created first and
  // submitted second, and when the second call failed (approval-api down) the
  // catch below swallowed it — no message, no navigation, the form still armed.
  // The operator, seeing nothing happen, clicked again; the second attempt was
  // refused ("already claimed by an active PA") and the real PA sat in `draft`
  // where nobody was looking for it.
  //
  // So: the created document is ALWAYS navigated to. Submission is the step
  // that may fail, and when it does the operator lands on the PA that exists —
  // which carries its own Submit action — with the reason stated.
  const finishCreate = async (newPa: { id: string; status: string }) => {
    // ISS-0231: the picked files go up first, so approvers see them from the
    // start. A file that fails leaves the PA a draft (not submitted) and says
    // which, so it can be attached on the PA before submitting.
    const failedUploads: string[] = []
    for (const file of attachments) {
      try {
        await paAttachmentService.upload(newPa.id, file)
      } catch {
        failedUploads.push(file.name)
      }
    }
    const asDraft = saveModeRef.current === 'draft'
    let submitError: string | null = null
    try {
      if (newPa.status === 'draft' && !asDraft && failedUploads.length === 0) {
        await paService.action(newPa.id, { action: 'submit' })
      }
    } catch (err) {
      submitError = err instanceof Error ? err.message : 'Unknown error'
    }
    await queryClient.invalidateQueries({ queryKey: ['pas'] })
    if (isAgreementMode) await queryClient.invalidateQueries({ queryKey: ['agreements'] })
    if (failedUploads.length > 0) {
      rememberSubmitFailure(
        newPa.id,
        `Payment application saved as a draft, but ${failedUploads.length === 1 ? 'this file' : 'these files'} ` +
        `could not be uploaded: ${failedUploads.join(', ')}. Attach ${failedUploads.length === 1 ? 'it' : 'them'} ` +
        `under Edit${asDraft ? '' : ', then Submit'}.`,
      )
      replaceTab(`/pa/${newPa.id}`)
      return
    }
    // Save as Draft (PRD §3.15.2 "Save Draft"): the draft's own page.
    if (asDraft) {
      replaceTab(`/pa/${newPa.id}`)
      return
    }
    if (submitError) {
      // Said on the draft's page, not in a browser pop-up (ISS-0188).
      rememberSubmitFailure(
        newPa.id,
        `Payment application created, but it could not be submitted for approval: ${submitError} ` +
        'It has been saved as a draft — use Submit to try again.',
      )
      replaceTab(`/pa/${newPa.id}`)
      return
    }
    replaceTab('/pa')
  }

  const handleSubmit = async () => {
    setSubmitted(true)
    // A second click while the first request is still open creates a SECOND
    // payment application for the same invoices.
    if (createPa.isPending) return
    // PO route only (agreement PAs are exempt): the server refuses this too,
    // but the notice under the list already says which invoices to untick.
    if (!isAgreementMode && dueWindowViolation(selectedInvoices)) return
    if (isAgreementMode) {
      if (!agreement) return
      if (!title.trim() || subtotalNum <= 0 || taxNum < 0 || taxMissing) return
      if (selectedInvoiceIds.size === 0) return
      if (netPayable <= 0) return
      try {
        const newPa = await createPa.mutateAsync({
          title: title.trim(),
          pa_type: 'regular',
          currency: agreement.currency,
          subtotal: subtotalNum,
          tax_amount: taxNum,
          tax_code: taxNum > 0 ? paTaxCode ?? undefined : null,
          tax_rate: taxNum > 0
            ? (paTaxRate > 0 ? paTaxRate : subtotalNum > 0 ? Number((taxNum / subtotalNum).toFixed(4)) : null)
            : null,
          shipping_amount: shippingNum || undefined,
          other_charges: otherNum || undefined,
          other_charges_note: otherNum > 0 ? otherChargesNote.trim() || undefined : undefined,
          vendor_id: agreement.vendor_id,
          vendor_name: agreement.vendor_name,
          agreement_id: agreement.id,
          invoice_ids: Array.from(selectedInvoiceIds),
          notes: notes.trim() || undefined,
        })
        await finishCreate(newPa)
      } catch {
        // POST /pa itself failed — surfaced by the mutation's error state below.
      }
      return
    }
    if (!selectedPo) return
    if (isMultiPo && paType !== 'regular') return
    if (selectedPos.some((p) => p.vendor_id !== selectedPos[0].vendor_id)) return
    if (selectedPos.some((p) => (p.currency ?? 'CAD') !== (selectedPos[0].currency ?? 'CAD'))) return

    if (!title.trim() || subtotalNum <= 0 || taxNum < 0 || taxMissing) return
    if (!isSettlementType && netPayable <= 0) return
    if (isSettlementType && (appliedNum > grossTotal + 0.01)) return
    if (appliedAbovePrepaid) return
    // Same bounds as the on-page message above — sending 120% only bought a
    // second, raw copy of it in a browser pop-up (ISS-0115).
    if (paType === 'prepayment' && (!prepaymentPct || !expectedSettlement || settlementDateInvalid || prepayPctNum <= 0 || prepayPctNum > 100
      || priorPrepaidPct + prepayPctNum > 100)) return
    if (isSettlementType && !prepaymentPaId) return
    if (receiptOverrideMissing) return
    try {
      // Lines from every PO on the payment, each still carrying its own
      // po_line_id so the PA's lines stay traceable to the order they came from.
      // A prepayment's single line is built by the server from the %.
      const paLineItems = isPrepayment ? undefined : derivedLines
        ? derivedLines.map(({ line_total: _lt, ...l }) => l)
        : selectedPos.flatMap((p) =>
        p.line_items
          .filter((l) => selectedLineIds.has(l.id))
          .map((l) => ({
            po_line_id: l.id,
            description: l.description,
            qty: Number(l.qty),
            unit: l.unit,
            unit_price: Number(l.unit_price),
          }))
      )
      const newPa = await createPa.mutateAsync({
        title: title.trim(),
        pa_type: paType,
        currency: selectedPo.currency,
        subtotal: subtotalNum,
        tax_amount: taxNum,
        tax_code: taxNum > 0 ? paTaxCode ?? undefined : null,
        // Keep the rate snapshot consistent with the actual tax: use the PO rate
        // when it's usable, otherwise derive it from the invoice-driven amounts so
        // we never persist tax_amount > 0 alongside a 0 rate.
        tax_rate: taxNum > 0
          ? (paTaxRate > 0 ? paTaxRate : subtotalNum > 0 ? Number((taxNum / subtotalNum).toFixed(4)) : null)
          : null,
        shipping_amount: shippingNum || undefined,
        other_charges: otherNum || undefined,
        other_charges_note: otherNum > 0 ? otherChargesNote.trim() || undefined : undefined,
        vendor_id: selectedPo.vendor_id,
        vendor_name: selectedPo.vendor_name,
        // po_ids is the full set, primary first; po_id is sent too so a backend
        // that predates multi-PO (or any other reader of the body) still sees
        // the primary order.
        po_id: selectedPo.id,
        po_ids: selectedPos.map((p) => p.id),
        invoice_ids: Array.from(selectedInvoiceIds),
        gr_ids: Array.from(selectedGrIds),
        prepayment_pct: paType === 'prepayment' ? parseFloat(prepaymentPct) : undefined,
        expected_settlement_date: paType === 'prepayment' ? expectedSettlement : undefined,
        prepayment_pa_id: isSettlementType ? prepaymentPaId || undefined : undefined,
        // Sent as shown: an amount above what was prepaid is refused above
        // (PP-012, ISS-0430), never lowered here. Any shortfall (final > prepaid)
        // is the remaining balance to pay; any excess prepaid is the overpayment,
        // detected backend-side and routed to a credit-note confirmation.
        prepayment_applied: isSettlementType ? (appliedNum || undefined) : undefined,
        line_items: paLineItems,
        notes: notes.trim() || undefined,
        receipt_override: receiptBlocked && receiptOverride,
        receipt_override_reason: receiptBlocked && receiptOverride ? receiptOverrideReason.trim() : null,
      })
      // net==0 settlements are finalized by the backend at creation (auto-reconciled
      // or queued for finance confirmation) and are no longer 'draft' — only submit
      // documents that still need the standard approval flow. finishCreate holds
      // that rule, and the recovery when the submit half fails.
      await finishCreate(newPa)
    } catch {
      // POST /pa itself failed — surfaced by the mutation's error state below.
    }
  }

  return (
    <div className="flex flex-col gap-6 max-w-4xl">
      {/* Header */}
      <div className="flex items-center gap-3">
        <Button aria-label="Back" variant="subtle" size="icon-sm" onClick={() => replaceTab('/pa')}>
          <ArrowLeft className="h-5 w-5" />
        </Button>
        <div>
          <h1 className="text-2xl font-semibold text-fg">New Payment Application</h1>
          <p className="text-sm text-fg-muted mt-0.5">
            {isAgreementMode ? 'Create a payment request against an agreement' : 'Create a payment request linked to a PO'}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        {/* Main form */}
        <div className="lg:col-span-2 min-w-0 flex flex-col gap-5">

          {/* ── Step 1 — Select PO / Agreement ─────────────────────────────── */}
          {isAgreementMode ? (
            <Card className="p-5 flex flex-col gap-4">
              <h2 className="text-sm font-semibold text-fg flex items-center gap-2">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-fill text-fg-on-accent-fill text-2xs font-semibold">1</span>
                Agreement
              </h2>
              {agreementLoadError ? (
                <div className="rounded-lg border border-danger-line bg-danger-soft px-4 py-3 flex items-start gap-2">
                  <AlertTriangle className="h-4 w-4 text-danger-fg mt-0.5 shrink-0" />
                  <div>
                    <p className="text-sm font-medium text-danger-fg">Could not load this agreement.</p>
                    <p className="text-xs text-danger-fg mt-0.5">
                      It may not exist, or you may not have permission to view it. Check the link and try again.
                    </p>
                  </div>
                </div>
              ) : !agreement ? (
                <p className="px-3 py-4 text-xs text-fg-muted text-center">Loading agreement…</p>
              ) : (
                <div className="rounded-lg border border-line bg-surface-subtle px-4 py-3">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-semibold text-primary-700">{agreement.number}</span>
                    <StatusBadge status={agreement.status as DocumentStatus} />
                  </div>
                  <div className="text-sm text-fg-secondary mt-0.5">{agreement.title}</div>
                  <div className="text-xs text-fg-muted mt-0.5">{agreement.vendor_name}</div>
                  <div className="mt-2 flex items-center justify-between gap-2 text-2xs text-fg-muted">
                    <span>
                      Consumed (pre-tax) {formatAmount(agreementConsumed, agreement.currency)}
                      {agreementCeiling !== null ? ` / NTE ${formatAmount(agreementCeiling, agreement.currency)}` : ' / No ceiling'}
                    </span>
                    {agreementOverCeiling && (
                      <span className="inline-flex items-center gap-1 font-medium text-warning-fg">
                        <AlertTriangle className="h-3 w-3" /> Over ceiling — warning only
                      </span>
                    )}
                  </div>
                  <p className="text-2xs text-fg-muted mt-2">
                    No purchase order and no goods receipt on this route — the agreement is the
                    authorization and the matched invoice(s) below are the evidence.
                  </p>
                </div>
              )}
            </Card>
          ) : (
          <Card className="p-5 flex flex-col gap-4">
            <h2 className="text-sm font-semibold text-fg flex items-center gap-2">
              <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-fill text-fg-on-accent-fill text-2xs font-semibold">1</span>
              {lockedFromSettle || (fromTask && !changingPo)
                ? (isMultiPo ? 'Purchase Orders' : 'Purchase Order')
                : 'Select Purchase Order(s)'}
              {selectedPos.length > 1 && (
                <span className="ml-auto text-2xs font-normal text-fg-muted">
                  {selectedPos.length} POs on this payment
                </span>
              )}
            </h2>

            {lockedFromSettle ? (
              selectedPo ? (
                <div className="rounded-lg border border-line bg-surface-subtle px-4 py-3">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-semibold text-primary-700">{selectedPo.number}</span>
                    <span className="font-mono text-xs font-semibold text-fg">{formatAmount(selectedPo.total, selectedPo.currency)}</span>
                  </div>
                  <div className="text-sm text-fg-secondary mt-0.5">{selectedPo.title}</div>
                  <div className="text-xs text-fg-muted mt-0.5">{selectedPo.vendor_name}</div>
                  <p className="text-2xs text-fg-muted mt-2">Locked — settling prepayment {sourcePrepay?.pa_number}.</p>
                </div>
              ) : (
                <p className="px-3 py-4 text-xs text-fg-muted text-center">Loading prepayment…</p>
              )
            ) : fromTask && !changingPo && (selectedPo || posData === undefined) ? (
              selectedPo ? (
                <div className="rounded-lg border border-line bg-surface-subtle px-4 py-3">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-semibold text-primary-700">{selectedPo.number}</span>
                    <span className="font-mono text-xs font-semibold text-fg">{formatAmount(selectedPo.total, selectedPo.currency)}</span>
                  </div>
                  <div className="text-sm text-fg-secondary mt-0.5">{selectedPo.title}</div>
                  <div className="text-xs text-fg-muted mt-0.5">{selectedPo.vendor_name}</div>
                  <div className="mt-2 flex items-center justify-between">
                    <p className="text-2xs text-fg-muted">Pre-filled from the linked PO.</p>
                    <Button variant="link"
                      type="button"
                      onClick={() => setChangingPo(true)}
                      className="text-2xs"
                    >
                      Change or add POs
                    </Button>
                  </div>
                </div>
              ) : (
                <p className="px-3 py-4 text-xs text-fg-muted text-center">Loading purchase order…</p>
              )
            ) : (
              <div className="flex flex-col gap-2">
                <Input inputSize="sm"
                  value={poSearch}
                  onChange={(e) => setPoSearch(e.target.value)}
                  placeholder="Search PO # or vendor…"
                 
                />
                <p className="text-2xs text-fg-muted">
                  Tick every purchase order this payment settles. They must share a vendor
                  and a currency; the first one ticked is the primary PO.
                </p>
                <div className="rounded-lg border border-line max-h-56 overflow-y-auto">
                  {posLoading ? (
                    <p className="px-3 py-4 text-xs text-fg-muted text-center">Loading…</p>
                  ) : filteredPos.length === 0 ? (
                    <p className="px-3 py-4 text-xs text-fg-muted text-center">No eligible POs found</p>
                  ) : (
                    filteredPos.map((po) => {
                      const isChecked = selectedPoIds.includes(po.id)
                      // A ticked PO is never blocked — the operator must always be
                      // able to un-tick their way out of a selection.
                      const blockedReason = isChecked ? null : poJoinBlockedReason(po)
                      const isPrimary = selectedPoIds[0] === po.id
                      return (
                        <label
                          key={po.id}
                          className={cn(
                            'flex items-start gap-3 px-4 py-3 border-b border-line-subtle last:border-0 transition-colors',
                            blockedReason
                              ? 'cursor-not-allowed bg-surface-subtle opacity-60'
                              : 'cursor-pointer hover:bg-primary-50',
                            isChecked && 'bg-primary-50',
                          )}
                        >
                          <Checkbox
                           
                            checked={isChecked}
                            disabled={Boolean(blockedReason)}
                            onChange={() => !blockedReason && togglePo(po.id)}
                            className="mt-0.5 disabled:opacity-50"
                          />
                          <div className="flex-1 min-w-0">
                            <div className="flex items-center justify-between gap-2">
                              <span className="flex items-center gap-2 min-w-0">
                                <span className="font-mono text-xs font-semibold text-primary-700">{po.number}</span>
                                {isPrimary && selectedPoIds.length > 1 && (
                                  <Badge variant="accent" size="sm" className="shrink-0">
                                    Primary
                                  </Badge>
                                )}
                                {blockedReason && (
                                  <Badge size="sm" className="shrink-0">
                                    {blockedReason}
                                  </Badge>
                                )}
                              </span>
                              <span className="font-mono text-xs font-semibold text-fg">{formatAmount(po.total, po.currency)}</span>
                            </div>
                            <div className="text-sm text-fg-secondary mt-0.5">{po.title}</div>
                            <div className="text-xs text-fg-muted mt-0.5">{po.vendor_name}</div>
                          </div>
                        </label>
                      )
                    })
                  )}
                </div>
                {isCrossDepartment && (
                  <div className="flex items-start gap-2 rounded-lg border border-warning-line bg-warning-soft px-3 py-2">
                    <AlertTriangle className="h-4 w-4 text-warning-fg mt-0.5 shrink-0" />
                    <p className="text-2xs text-warning-fg">
                      These purchase orders belong to {spannedDepartments.size} different departments.
                      No single Department Manager or Director covers all of them, so those two steps
                      are skipped (shown struck through on the approval timeline with the reason) and
                      the payment is approved at GM/OPM level instead — by whichever post is set for
                      cross-department payments in Approval Routing.
                    </p>
                  </div>
                )}
                {selectedPos.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 px-3 py-2">
                    <span className="text-2xs font-medium text-primary-700">On this payment:</span>
                    {selectedPos.map((p) => (
                      <span
                        key={p.id}
                        className="inline-flex items-center gap-1 rounded-full bg-surface px-2 py-0.5 font-mono text-2xs font-semibold text-primary-700 ring-1 ring-primary-200"
                      >
                        {p.number}
                        <Button variant="link"
                          type="button"
                          onClick={() => togglePo(p.id)}
                         
                          aria-label={`Remove ${p.number} from this payment`}
                        >
                          ×
                        </Button>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </Card>
          )}

          {/* ── Step 2 — Link Invoices / GRs + PA Type (PO mode only) ──────── */}
          {!isAgreementMode && selectedPo && (
            <Card className="p-5 flex flex-col gap-5">
              <h2 className="text-sm font-semibold text-fg flex items-center gap-2">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-fill text-fg-on-accent-fill text-2xs font-semibold">2</span>
                Link Invoices & Goods Receipts
              </h2>

              {/* Invoices multi-select */}
              <div className="flex flex-col gap-2">
                <p className="text-xs font-medium text-fg-secondary flex items-center gap-1.5">
                  <FileText className="h-3.5 w-3.5" /> Invoices for {isMultiPo ? 'these POs' : 'this PO'}
                  <span className="text-fg-muted font-normal">(select all that apply)</span>
                </p>
                {selectablePoInvoices.length === 0 ? (
                  <p className={cn(
                    'text-xs italic px-3 py-2 border rounded-lg',
                    invoiceRequiredMissing
                      ? 'text-danger-fg border-danger-line bg-danger-soft not-italic'
                      : 'text-fg-muted border-line bg-surface-subtle',
                  )}>
                    {/* Three different facts, and telling them apart matters:
                        nothing has been invoiced yet, everything invoiced is
                        already on another payment, or the first of those while
                        the form is demanding an invoice. Saying "upload and
                        match the invoice first" when the invoice exists and is
                        simply spoken for sends the operator hunting. */}
                    {docInvoices.length > 0
                      ? `Nothing left to pay on the selected PO(s) — ${claimedLabel(docInvoices)}`
                      : invoiceRequiredMissing
                        ? 'No invoice on the selected PO(s) yet — a payment must settle an invoice. Upload and match the invoice first.'
                        : 'No invoices found for the selected PO(s) yet'}
                  </p>
                ) : (
                  <div className="flex flex-col gap-1.5">
                    <div className={cn(invoiceRequiredMissing && 'rounded-lg ring-1 ring-danger-400')}>
                      <InvoiceSelectList
                        invoices={selectablePoInvoices}
                        selectedIds={selectedInvoiceIds}
                        onToggle={toggleInvoice}
                        enforceDueWindow
                      />
                    </div>
                    {claimedLabel(docInvoices) && (
                      <p className="text-2xs text-fg-muted">{claimedLabel(docInvoices)}</p>
                    )}
                  </div>
                )}
              </div>

              {/* GRs multi-select */}
              <div className="flex flex-col gap-2">
                <p className="text-xs font-medium text-fg-secondary flex items-center gap-1.5">
                  <Package className="h-3.5 w-3.5" /> Goods / Service Receipts for {isMultiPo ? 'these POs' : 'this PO'}
                  <span className="text-fg-muted font-normal">(ticked automatically from the invoices above)</span>
                </p>
                {poGrs.length === 0 ? (
                  <p className="text-xs text-fg-muted italic px-3 py-2 border border-line rounded-lg bg-surface-subtle">
                    No goods receipts found for the selected PO(s) yet
                  </p>
                ) : (
                  <div className="rounded-lg border border-line divide-y divide-line-subtle">
                    {poGrs.map((gr) => (
                      <label
                        key={gr.id}
                        className={cn(
                          'flex items-center gap-3 px-4 py-3 cursor-pointer hover:bg-primary-50 transition-colors',
                          selectedGrIds.has(gr.id) && 'bg-primary-50'
                        )}
                      >
                        <Checkbox
                         
                          checked={selectedGrIds.has(gr.id)}
                          onChange={() => toggleGr(gr.id)}
                         
                        />
                        <div className="flex-1 min-w-0">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono text-xs font-semibold text-primary-700">{gr.number}</span>
                            <span className="text-xs capitalize text-fg-secondary">{gr.status.replace(/_/g, ' ')}</span>
                          </div>
                          <div className="text-xs text-fg-muted mt-0.5">
                            {gr.gr_type === 'physical' ? 'Physical' : 'Service'} · Received {formatDate(gr.received_at)}
                          </div>
                        </div>
                      </label>
                    ))}
                  </div>
                )}
              </div>

              {derivedLines ? (
                <DerivedPaLinesTable lines={derivedLines} currency={selectedPo.currency} />
              ) : (<>
              {/* PO Line Items */}
              <div className="flex flex-col gap-2">
                <p className="text-xs font-medium text-fg-secondary flex items-center gap-1.5">
                  <CircleDot className="h-3.5 w-3.5" /> PO Line Items
                  <span className="text-fg-muted font-normal">(select items covered by this PA)</span>
                </p>
                <div className="rounded-lg border border-line overflow-hidden">
                  <Table density="compact">
                    <THead>
                      <Tr>
                        <Th className="w-8"></Th>
                        <Th>Description</Th>
                        <Th align="right" className="w-20">Ordered</Th>
                        <Th align="right" className="w-20">Received</Th>
                        <Th align="right" className="w-28">Line Total</Th>
                      </Tr>
                    </THead>
                    <TBody>
                      {selectedPos.flatMap((po) => [
                        // With more than one PO on the payment the lines have to
                        // say which order they came from — otherwise two orders'
                        // items sit in one anonymous list and the operator cannot
                        // tell what they are ticking.
                        ...(isMultiPo ? [(
                          <Tr key={`hdr-${po.id}`} className="bg-surface-sunken/70">
                            <Td colSpan={5}>
                              <span className="font-mono text-2xs font-semibold text-primary-700">{po.number}</span>
                              <span className="ml-2 text-2xs text-fg-muted">{po.title}</span>
                            </Td>
                          </Tr>
                        )] : []),
                        ...po.line_items.map((line, idx) => {
                        const receivedQty = receivedQtyByPoLineId[line.id] ?? 0
                        const isReceived  = receivedQty > 0
                        const isSelected  = selectedLineIds.has(line.id)
                        return (
                          <Tr
                            key={line.id}
                            className={cn(
                              'border-b border-line-subtle last:border-0 cursor-pointer hover:bg-primary-50 transition-colors',
                              isSelected && 'bg-primary-50',
                              idx % 2 === 1 && !isSelected && 'bg-surface-subtle/50'
                            )}
                            onClick={() => toggleLine(line.id)}
                          >
                            <Td align="center">
                              <Checkbox
                               
                                checked={isSelected}
                                onChange={() => toggleLine(line.id)}
                                onClick={(e) => e.stopPropagation()}
                                className="h-3.5 w-3.5"
                              />
                            </Td>
                            <Td>
                              <div className="text-fg font-medium">{line.description}</div>
                              {line.material_id && <div className="text-fg-muted font-mono mt-0.5">{line.material_id}</div>}
                              <div className={cn(
                                'inline-flex items-center gap-1 mt-0.5 text-2xs font-medium',
                                isReceived ? 'text-success-fg' : 'text-fg-muted'
                              )}>
                                <span className={cn('h-1.5 w-1.5 rounded-full', isReceived ? 'bg-success-solid' : 'bg-line-strong')} />
                                {isReceived ? `Received (${receivedQty} ${line.unit})` : 'Not yet received'}
                              </div>
                            </Td>
                            <Td align="right" className="font-mono text-fg-muted">{formatQty(line.qty)} {line.unit}</Td>
                            <Td align="right" className="font-mono font-medium text-fg-secondary">
                              {receivedQty > 0 ? `${receivedQty} ${line.unit}` : '—'}
                            </Td>
                            <Td align="right" className="font-mono font-semibold text-fg">
                              {formatAmount(line.line_total, po.currency)}
                            </Td>
                          </Tr>
                        )
                        }),
                      ])}
                    </TBody>
                  </Table>
                  {selectedLineIds.size > 0 && (
                    <div className="flex items-center justify-between px-4 py-2 border-t border-line bg-primary-50">
                      <span className="text-xs text-primary-700 font-medium">{selectedLineIds.size} line{selectedLineIds.size !== 1 ? 's' : ''} selected</span>
                      <span className="text-xs font-mono font-semibold text-primary-700">
                        {formatAmount(autoSubtotal, selectedPo.currency)}
                      </span>
                    </div>
                  )}
                </div>
              </div>
              </>)}

              {/* PA Type — the choices follow the PO's prepayment flag: a prepaid
                  PO can only be paid via prepayment/settlement, a standard PO only
                  via a regular payment. Type is never a free-form user choice. */}
              <div className="flex flex-col gap-2">
                <p className="text-xs font-medium text-fg-secondary">Payment Type</p>
                <div className="grid grid-cols-2 gap-3">
                  {(selectedPo.is_prepaid && !isMultiPo
                    ? [
                        { value: 'prepayment' as const,  label: 'Prepayment',       desc: 'Advance payment before full GR/invoice' },
                        { value: 'settlement' as const,  label: 'Settlement',       desc: 'Reconcile a prepayment; pays only the remaining balance' },
                      ]
                    : [
                        { value: 'regular' as const,     label: 'Regular Payment',  desc: 'Standard payment against invoice / GR' },
                      ]
                  ).map((opt) => (
                    <ChoiceCard selected={paType === opt.value} className="p-3"                      key={opt.value}
                      type="button"
                      onClick={() => setPaType(opt.value)}>
                      <p className={cn('text-sm font-semibold', paType === opt.value ? 'text-primary-700' : 'text-fg')}>{opt.label}</p>
                      <p className="text-xs text-fg-muted mt-0.5">{opt.desc}</p>
                    </ChoiceCard>
                  ))}
                </div>
                {isMultiPo && selectedPos.some((p) => p.is_prepaid) && (
                  <p className="text-2xs text-fg-muted">
                    A payment covering several POs is always a regular payment — prepayment and
                    settlement are raised against a single order. Un-tick the others to prepay one.
                  </p>
                )}

                {isSettlementType && !isAgreementMode && (
                  <div className="flex flex-col gap-2 rounded-lg border border-warning-line bg-warning-soft p-4 mt-1">
                    <p className="text-xs text-warning-fg font-medium">
                      Settlement reconciles a prepayment after delivery; it pays only the remaining balance (final invoice − prepaid).
                    </p>
                    <div className="flex flex-col gap-1">
                      <label className="text-xs font-medium text-fg-secondary">
                        Original Prepayment PA <span className="text-danger-fg">*</span>
                      </label>
                      <Select
                        value={prepaymentPaId}
                        onChange={(e) => setPrepaymentPaId(e.target.value)}
                        disabled={lockedFromSettle}
                        className="w-full" error={submitted && !prepaymentPaId}
                      >
                        <option value="">Select a prepayment PA…</option>
                        {linkablePrepayments.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.pa_number} · {formatAmount(p.payment_amount, p.currency)}
                            {p.settlement_status ? ` · ${p.settlement_status}` : ''}
                          </option>
                        ))}
                      </Select>
                      {linkablePrepayments.length === 0 && (
                        <p className="text-2xs text-fg-muted">No prepayment PAs found for this PO.</p>
                      )}
                      <p className="text-2xs text-fg-muted">
                        The prepayment this {paType} reconciles. Auto-loaded from the selected PO.
                      </p>
                    </div>
                    {settlementPool.length > 1 && (
                      <div className="flex flex-col gap-1 rounded-md border border-warning-line bg-surface px-3 py-2">
                        <p className="text-xs font-medium text-fg-secondary">
                          This {paType} reconciles all {settlementPool.length} prepayments on this PO:
                        </p>
                        {settlementPool.map((p) => (
                          <p key={p.id} className="text-xs text-fg-secondary flex justify-between gap-3">
                            <span>{p.pa_number}{p.prepayment_pct != null ? ` · ${Number(p.prepayment_pct)}%` : ''}</span>
                            <span className="font-mono">{formatAmount(p.payment_amount, p.currency)}</span>
                          </p>
                        ))}
                        <p className="text-xs font-semibold text-fg flex justify-between gap-3 border-t border-line-subtle pt-1">
                          <span>Total prepaid</span>
                          <span className="font-mono">{formatAmount(prepaidAmount, formCurrency)}</span>
                        </p>
                      </div>
                    )}
                    {unpaidStages.length > 0 && (
                      <p className="text-2xs text-danger-fg">
                        Prepayment {unpaidStages.map((p) => p.pa_number).join(', ')} on this PO is not paid yet.
                        Wait until it is paid, or cancel it, before settling — the settlement covers every prepayment on the PO.
                      </p>
                    )}
                  </div>
                )}

                {paType === 'prepayment' && (
                  <div className="flex flex-col gap-3 rounded-lg border border-info-line bg-info-soft p-4 mt-1">
                    <div className="flex items-start gap-2 text-xs text-info-fg">
                      <Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />
                      Prepayment requires settlement after goods/services are received and the final invoice is matched.
                    </div>
                    {linkablePrepayments.length > 0 && (
                      <p className="text-xs text-info-fg">
                        Already prepaid on this PO: {linkablePrepayments.map((p) =>
                          `${p.pa_number} (${Number(p.prepayment_pct ?? 0)}%, ${p.status})`).join(', ')}
                        {' '}— {priorPrepaidPct}% in total. This stage adds to it; all stages are
                        settled together by one Settlement PA.
                      </p>
                    )}
                    <div className="grid grid-cols-2 gap-3">
                      <div className="flex flex-col gap-1">
                        <label className="text-xs font-medium text-fg-secondary">
                          Prepayment % <span className="text-danger-fg">*</span>
                        </label>
                        <div className="relative">
                          <Input
                            type="number" min={1} max={100} step={1}
                            value={prepaymentPct}
                            onChange={(e) => setPrepaymentPct(e.target.value)}
                            error={!!(submitted && (!prepaymentPct || parseFloat(prepaymentPct) <= 0 || parseFloat(prepaymentPct) > 100))} className="pl-3 pr-8 font-mono"
                          />
                          <span className="absolute right-3 top-2 text-sm text-fg-muted">%</span>
                        </div>
                      </div>
                      <div className="flex flex-col gap-1">
                        <label className="text-xs font-medium text-fg-secondary">
                          Expected Settlement Date <span className="text-danger-fg">*</span>
                        </label>
                        <Input
                          type="date"
                          max="9999-12-31"
                          value={expectedSettlement}
                          onChange={(e) => setExpectedSettlement(e.target.value)}
                          error={!!(submitted && (!expectedSettlement || settlementDateInvalid))}
                        />
                        {submitted && settlementDateInvalid && (
                          <p className="text-xs text-danger-fg">Expected Settlement Date is not a valid date</p>
                        )}
                      </div>
                    </div>
                    <p className="text-2xs text-info-fg">
                      Pre-tax = {prepayPctNum || 0}% × PO pre-tax {formatAmount(prepayBase, selectedPo.currency)}
                      {' '}= {formatAmount(prepayPretax, selectedPo.currency)}
                    </p>
                  </div>
                )}
              </div>
            </Card>
          )}

          {/* ── Step 2 (agreement mode) — Link Invoices only ────────────────── */}
          {isAgreementMode && (
            <Card className="p-5 flex flex-col gap-4">
              <h2 className="text-sm font-semibold text-fg flex items-center gap-2">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-fill text-fg-on-accent-fill text-2xs font-semibold">2</span>
                Link Invoices
              </h2>
              <div className="flex flex-col gap-2">
                <p className="text-xs font-medium text-fg-secondary flex items-center gap-1.5">
                  <FileText className="h-3.5 w-3.5" /> Invoices matched to this agreement
                  <span className="text-fg-muted font-normal">(select all that apply)</span>
                </p>
                <p className="text-2xs text-fg-muted">
                  {agreement?.agreement_type === 'house_account' ? (
                    <>
                      No purchase order and no goods receipt on this route — the receipts attached
                      to an invoice are its evidence. Only unpaid invoices that already carry
                      receipts are ticked for you; an invoice settled without receipt evidence can
                      still be paid, but tick it deliberately. There is no PO-line selection to make.
                    </>
                  ) : (
                    <>
                      No purchase order and no goods receipt on this route — the matched invoice(s)
                      are the evidence. There is no PO-line or goods-receipt selection to make.
                    </>
                  )}
                </p>
                {selectableAgreementInvoices.length === 0 ? (
                  <p className="text-xs text-fg-muted italic px-3 py-2 border border-line rounded-lg bg-surface-subtle">
                    {agreementInvoiceCandidates.length > 0
                      ? `Nothing left to pay on this agreement — ${claimedLabel(agreementInvoiceCandidates)}`
                      : 'No unpaid invoices matched to this agreement yet.'}
                  </p>
                ) : (
                  <div className="flex flex-col gap-1.5">
                    <InvoiceSelectList
                      invoices={selectableAgreementInvoices}
                      selectedIds={selectedInvoiceIds}
                      onToggle={toggleInvoice}
                      enforceDueWindow={false}
                    />
                    {claimedLabel(agreementInvoiceCandidates) && (
                      <p className="text-2xs text-fg-muted">{claimedLabel(agreementInvoiceCandidates)}</p>
                    )}
                  </div>
                )}
              </div>
              {agreementLines && (
                <DerivedPaLinesTable lines={agreementLines} currency={formCurrency} fromInvoiceLines />
              )}
            </Card>
          )}

          {/* ── Step 3 — Charge Breakdown & Details (shared by both modes) ─── */}
          {contextSelected && (
            <Card className="p-5 flex flex-col gap-5">
              <h2 className="text-sm font-semibold text-fg flex items-center gap-2">
                <span className="flex h-5 w-5 items-center justify-center rounded-full bg-accent-fill text-fg-on-accent-fill text-2xs font-semibold">3</span>
                Charge Breakdown & Details
              </h2>

              {/* Title */}
              <div className="flex flex-col gap-1">
                <label className="text-xs font-medium text-fg-secondary">
                  PA Title <span className="text-danger-fg">*</span>
                </label>
                <Input
                  type="text"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g. Monthly Cleaning Services — April 2026"
                  error={!!(submitted && !title.trim())}
                />
                {submitted && !title.trim() && (
                  <p className="text-xs text-danger-fg">PA Title is required</p>
                )}
              </div>

              {/* Charge breakdown */}
              <div className="flex flex-col gap-3">
                <p className="text-xs font-semibold text-fg-secondary">Charge Breakdown ({formCurrency})</p>

                <div className="grid grid-cols-2 gap-3">
                  {/* Pre-tax */}
                  <div className="flex flex-col gap-1">
                    <label className="text-xs font-medium text-fg-secondary">
                      Pre-tax Amount <span className="text-danger-fg">*</span>
                    </label>
                    <Input
                      type="number" min={0} step={0.01}
                      value={subtotal}
                      onChange={(e) => setSubtotal(e.target.value)}
                      readOnly={isPrepayment}
                      placeholder="0.00"
                      error={!!(submitted && subtotalNum <= 0)} className="font-mono"
                    />
                    {isPrepayment && (
                      <p className="text-2xs text-fg-muted">Prepayment % × PO pre-tax — change the % to change it</p>
                    )}
                    {submitted && subtotalNum <= 0 && (
                      <p className="text-xs text-danger-fg">Pre-tax amount is required</p>
                    )}
                  </div>

                  {/* Tax */}
                  <div className="flex flex-col gap-1">
                    <label className="text-xs font-medium text-fg-secondary">
                      Tax Amount <span className="text-danger-fg">*</span>
                      {isPrepayment && !taxManuallyEdited && (
                        <span className="ml-1.5 text-2xs font-normal text-fg-muted">same share of the PO's tax</span>
                      )}
                      {!isPrepayment && !taxManuallyEdited && hasLinkedInvoices && (
                        <span className="ml-1.5 text-2xs font-normal text-fg-muted">from invoice</span>
                      )}
                      {!isPrepayment && !taxManuallyEdited && !hasLinkedInvoices && formCurrency === 'CAD' && subtotalNum > 0 && (
                        <span className="ml-1.5 text-2xs font-normal text-fg-muted">{`${(paTaxRate * 100).toFixed(0)}% HST`}</span>
                      )}
                    </label>
                    <Input
                      type="number" min={0} step={0.01}
                      value={taxAmount}
                      onChange={(e) => { setTaxAmount(e.target.value); setTaxManuallyEdited(true) }}
                      placeholder="0.00"
                      error={!!(submitted && (taxNum < 0 || taxMissing))} className="font-mono"
                    />
                  </div>

                  {/* Shipping */}
                  <div className="flex flex-col gap-1">
                    <label className="text-xs font-medium text-fg-secondary">
                      Shipping / Freight
                      <span className="text-fg-muted font-normal ml-1">(optional)</span>
                    </label>
                    <Input
                      type="number" min={0} step={0.01}
                      value={shippingAmount}
                      onChange={(e) => setShipping(e.target.value)}
                      placeholder="0.00"
                      className="font-mono"
                    />
                  </div>

                  {/* Other charges */}
                  <div className="flex flex-col gap-1">
                    <label className="text-xs font-medium text-fg-secondary">
                      Other Charges
                      <span className="text-fg-muted font-normal ml-1">(optional)</span>
                    </label>
                    <Input
                      type="number" min={0} step={0.01}
                      value={otherCharges}
                      onChange={(e) => setOther(e.target.value)}
                      placeholder="0.00"
                      className="font-mono"
                    />
                  </div>
                </div>

                {/* Other charges description */}
                {otherNum > 0 && (
                  <div className="flex flex-col gap-1">
                    <label className="text-xs font-medium text-fg-secondary">Other Charges Description</label>
                    <Input inputSize="sm"
                      type="text"
                      value={otherChargesNote}
                      onChange={(e) => setOtherNote(e.target.value)}
                      placeholder="Describe the other charges…"
                     
                    />
                  </div>
                )}

                {/* Prepayment applied (settlement / balance only) */}
                {isSettlementType && (
                  <div className="flex flex-col gap-1">
                    <label className="text-xs font-medium text-fg-secondary">
                      Prepayment Applied (deducted)
                    </label>
                    <Input
                      type="number" min={0} step={0.01}
                      value={prepaymentApplied}
                      onChange={(e) => { setPrepaymentApplied(e.target.value); setAppliedEdited(true) }}
                      placeholder="0.00"
                      className="font-mono"
                      error={appliedAbovePrepaid}
                    />
                    <p className="text-2xs text-fg-muted">
                      Amount already paid via the prepayment PA. Net payable = total − this.
                    </p>
                    {appliedAbovePrepaid && (
                      <p className="text-xs text-danger-fg">
                        Cannot exceed the amount prepaid on this PO: {formatAmount(prepaidAmount, formCurrency)}.
                      </p>
                    )}
                    {isOverpaid && (
                      <p className="text-xs text-warning-fg">
                        Total prepaid {formatAmount(prepaidAmount, formCurrency)} exceeds the final amount — only
                        the final amount is applied, net payable is 0; a credit note is expected for the difference.
                      </p>
                    )}
                  </div>
                )}

                {/* Total */}
                <div className="flex flex-col gap-1 rounded-xl border-2 border-primary-200 bg-primary-50 px-5 py-3">
                  {isSettlementType && appliedNum > 0 && (
                    <>
                      <div className="flex items-center justify-between text-xs text-fg-muted">
                        <span>Gross total</span>
                        <span className="font-mono">{formatAmount(grossTotal, formCurrency)}</span>
                      </div>
                      <div className="flex items-center justify-between text-xs text-fg-muted">
                        <span>Prepayment applied</span>
                        <span className="font-mono">−{formatAmount(appliedNum, formCurrency)}</span>
                      </div>
                    </>
                  )}
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-semibold text-fg-secondary">
                      {isSettlementType ? 'Net Payable' : 'Total Payment Amount'}
                    </span>
                    <span className={cn(
                      'font-mono font-semibold text-xl',
                      netPayable > 0 ? 'text-primary-700' : 'text-fg-faint'
                    )}>
                      {netPayable > 0 ? formatAmount(netPayable, formCurrency) : formatAmount(0, formCurrency)}
                    </span>
                  </div>
                  {isReconcileOnly && (
                    <p className="text-2xs text-fg-muted mt-1">
                      Fully covered by the prepayment — <strong>no payment will be made</strong>. This only
                      reconciles the prepayment{isOverpaid ? ' (overpaid — finance will confirm the credit note)' : ''}.
                    </p>
                  )}
                </div>
                {!isPrepayment && (
                  <OverInvoiceNotice
                    total={grossTotal}
                    invoices={docInvoices.filter((inv) => selectedInvoiceIds.has(inv.id))}
                    currency={formCurrency}
                  />
                )}
              </div>

              {/* Notes */}
              <div className="flex flex-col gap-1">
                <label className="text-xs font-medium text-fg-secondary">
                  Notes <span className="text-fg-muted font-normal">(optional)</span>
                </label>
                <Textarea
                  rows={3}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Add any payment instructions or notes for the finance team…"
                  className="resize-none"
                />
              </div>
            </Card>
          )}

          {/* Receipt gate — no matched, GR-backed invoice on this PO, or (with
              Collection Confirmation Required on) goods not collected yet */}
          {receiptBlocked && (
            <div className="rounded-md border border-warning-line bg-warning-soft px-4 py-3 flex flex-col gap-2">
              {blockedByCollection ? (
                <>
                  <p className="text-sm font-medium text-warning-fg">
                    The goods for {uncollectedPos.map((p) => p.number).join(', ')} have not been collected yet.
                  </p>
                  <p className="text-xs text-warning-fg">
                    Collection Confirmation is required before a PA. The requester records it on the goods receipt.
                  </p>
                </>
              ) : (
                <>
                  <p className="text-sm font-medium text-warning-fg">No goods receipt linked to a matched invoice yet.</p>
                  <p className="text-xs text-warning-fg">
                    A Payment Application normally requires goods to be received. Create a Goods Receipt first.
                  </p>
                </>
              )}
              {canOverride && (
                <label className="flex items-start gap-2 text-xs text-warning-fg">
                  <Checkbox
                   
                    checked={receiptOverride}
                    onChange={(e) => setReceiptOverride(e.target.checked)}
                    className="mt-0.5"
                  />
                  <span>
                    {blockedByCollection
                      ? 'Override — proceed before the goods are collected (a reason is required).'
                      : 'Override — proceed without goods receipt (a reason is required).'}
                  </span>
                </label>
              )}
              {canOverride && receiptOverride && (
                <Textarea
                  rows={2}
                  value={receiptOverrideReason}
                  onChange={(e) => setReceiptOverrideReason(e.target.value)}
                  placeholder="Reason for override"
                  className="resize-none"
                />
              )}
            </div>
          )}

          {/* Attachments (PRD §3.15.2, ISS-0231): staged here, uploaded once the
              PA is saved — the same files the edit page lists. */}
          {contextSelected && (
            <Card className="p-5 flex flex-col gap-2">
              <p className="text-sm font-semibold text-fg">Attachments</p>
              <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-line-strong bg-surface-subtle py-5 text-center transition-colors hover:border-primary-400 hover:bg-primary-50">
                <Upload className="h-5 w-5 text-fg-muted" />
                <span className="text-sm text-fg-muted">Drag &amp; drop or click to upload</span>
                <span className="text-xs text-fg-muted">{ATTACHMENT_RULE.hint}</span>
                <FileInput
                  multiple
                  accept={ATTACHMENT_RULE.accept}
                  className="hidden"
                  onChange={(e) => {
                    const { ok, problems } = partitionUploads(Array.from(e.target.files ?? []), ATTACHMENT_RULE)
                    e.target.value = ''
                    setAttachmentError(problems.length ? problems.join(' ') : null)
                    setAttachments((prev) => [...prev, ...ok])
                  }}
                />
              </label>
              {attachmentError && <p role="alert" className="text-xs text-danger-fg">{attachmentError}</p>}
              {attachments.length > 0 && (
                <ul className="flex flex-col gap-1.5">
                  {attachments.map((f, i) => (
                    <Card inset as="li" className="flex items-center justify-between px-3 py-2 text-sm" key={`${f.name}-${i}`}>
                      <span className="flex items-center gap-2 text-fg-secondary">
                        <Upload className="h-3.5 w-3.5 text-fg-muted" />
                        {f.name}
                        <span className="text-fg-muted">({formatBytes(f.size)})</span>
                      </span>
                      <Button variant="danger-ghost" size="icon-xs" aria-label={`Remove ${f.name}`} type="button"
                        onClick={() => setAttachments((a) => a.filter((_, j) => j !== i))}>
                        <X className="h-3.5 w-3.5" />
                      </Button>
                    </Card>
                  ))}
                </ul>
              )}
            </Card>
          )}

          {/* Errors — the form's own checks, then the server's refusal of the
              last Submit (shown here, not as a browser pop-up — ISS-0188) */}
          {shownErrors.length > 0 && (
            <div role="alert" className="rounded-lg border border-danger-line bg-danger-soft px-4 py-3 flex flex-col gap-1">
              {shownErrors.map((e) => (
                <p key={e} className="text-xs text-danger-fg flex items-center gap-1.5">
                  <AlertTriangle className="h-3 w-3 shrink-0" /> {e}
                </p>
              ))}
            </div>
          )}

          {/* Actions */}
          <div data-assistant-clear className="flex justify-end gap-3">
            <Button variant="secondary" onClick={() => replaceTab('/pa')}>Cancel</Button>
            {/* PRD §3.15.2 "Save Draft" (ISS-0231): same checks, not submitted. */}
            {!isReconcileOnly && (
              <Button
                variant="secondary"
                onClick={() => { saveModeRef.current = 'draft'; void handleSubmit() }}
                disabled={!contextSelected || receiptOverrideMissing || createPa.isPending}
              >
                Save as Draft
              </Button>
            )}
            <Button
              onClick={() => { saveModeRef.current = 'submit'; void handleSubmit() }}
              disabled={!contextSelected || receiptOverrideMissing || createPa.isPending}
              className="gap-2"
            >
              <CreditCard className="h-4 w-4" />
              {createPa.isPending
                ? 'Creating…'
                : isReconcileOnly ? 'Reconcile Prepayment' : 'Submit Payment Application'}
            </Button>
          </div>
        </div>

        {/* ── Sidebar — Payment Summary ───────────────────────────────────────── */}
        <div className="flex flex-col gap-4">
          <Card className="p-4 sticky top-6">
            <p className="text-xs font-semibold text-fg-secondary mb-3">Payment Summary</p>

            {!contextSelected ? (
              <p className="text-xs text-fg-muted text-center py-4">
                {isAgreementMode
                  ? (agreementLoadError ? 'Agreement failed to load.' : 'Loading agreement…')
                  : 'Select a PO to see summary'}
              </p>
            ) : (
              <div className="flex flex-col gap-3">
                <div className="flex flex-col gap-1.5 text-xs">
                  <div className="flex justify-between">
                    <span className="text-fg-muted">Vendor</span>
                    <span className="text-fg font-medium text-right max-w-[60%]">
                      {isAgreementMode ? agreement?.vendor_name : selectedPo?.vendor_name}
                    </span>
                  </div>
                  {!isAgreementMode && selectedPos.length > 1 && (
                    <div className="flex justify-between">
                      <span className="text-fg-muted">POs</span>
                      <span className="font-mono text-2xs text-fg text-right max-w-[60%]">
                        {selectedPos.map((p) => p.number).join(', ')}
                      </span>
                    </div>
                  )}
                  <div className="flex justify-between">
                    <span className="text-fg-muted">{isAgreementMode ? 'Agreement' : 'PO Total'}</span>
                    <span className="font-mono font-semibold text-fg">
                      {isAgreementMode
                        ? agreement?.number
                        /* Sum across every PO on the payment — showing only the
                           primary order's total next to a multi-PO payment reads
                           as though the payment were larger than the orders. */
                        : formatAmount(selectedPos.reduce((s, p) => s + Number(p.total), 0), formCurrency)}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-fg-muted">Invoices linked</span>
                    <span className="text-fg-secondary">{selectedInvoiceIds.size}</span>
                  </div>
                  {!isAgreementMode && (
                    <div className="flex justify-between">
                      <span className="text-fg-muted">GRs linked</span>
                      <span className="text-fg-secondary">{selectedGrIds.size}</span>
                    </div>
                  )}
                  <div className="flex justify-between">
                    <span className="text-fg-muted">Type</span>
                    <span className="text-fg-secondary capitalize">{paType}</span>
                  </div>
                </div>

                {/* Charge breakdown in sidebar */}
                {subtotalNum > 0 && (
                  <div className="border-t border-line pt-3 flex flex-col gap-1.5 text-xs">
                    <div className="flex justify-between text-fg-muted">
                      <span>Pre-tax</span>
                      <span className="font-mono">{formatAmount(subtotalNum, formCurrency)}</span>
                    </div>
                    <div className="flex justify-between text-fg-muted">
                      <span>Tax</span>
                      <span className="font-mono">{formatAmount(taxNum, formCurrency)}</span>
                    </div>
                    {shippingNum > 0 && (
                      <div className="flex justify-between text-fg-muted">
                        <span>Shipping</span>
                        <span className="font-mono">{formatAmount(shippingNum, formCurrency)}</span>
                      </div>
                    )}
                    {otherNum > 0 && (
                      <div className="flex justify-between text-fg-muted">
                        <span>Other</span>
                        <span className="font-mono">{formatAmount(otherNum, formCurrency)}</span>
                      </div>
                    )}
                    {isSettlementType && appliedNum > 0 && (
                      <div className="flex justify-between text-fg-muted">
                        <span>Prepayment applied</span>
                        <span className="font-mono">−{formatAmount(appliedNum, formCurrency)}</span>
                      </div>
                    )}
                    <div className="flex justify-between font-semibold text-fg border-t border-line pt-1.5 mt-0.5">
                      <span>{isSettlementType ? 'Net Payable' : 'Total'}</span>
                      <span className="font-mono">{formatAmount(netPayable, formCurrency)}</span>
                    </div>
                  </div>
                )}
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  )
}
