import { useState, useEffect, useRef } from 'react'
import { attachmentFailure } from '@/lib/attachmentRequest'
import { DropdownPortal, useAnchorRect } from '@/components/ui/DropdownPortal'
import { useSearchParams, useNavigate, Link } from 'react-router-dom'
import { IconButton, PageTitle, PageDescription, useReplaceTab, Checkbox, FileInput, Select, Textarea, MenuItem, Badge, Card, errorText } from '@uniops/shell'
import { epmsRoutes } from '@/app/routes'
import { ArrowLeft, Upload, X, Calendar, Search, Receipt, Check } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { FormField } from '@/components/ui/form-field'
import { PrLineItems, lineItemsTotal, validateLineItems } from '@/components/pr/PrLineItems'
import { draftLineErrors } from '@/components/pr/linePrice'
import { BudgetAccountSelect } from '@/components/budget/BudgetAccountSelect'
import { useConfig } from '@/hooks/useConfig'
import { formatAmount, formatBytes, cn } from '@/lib/utils'
import type { ProcurementType, PrLineItem, Currency } from '@/types'
import { enabledCurrencyOptions } from '@/lib/currencies'
import { useCreatePo } from '@/hooks/usePos'
import { poService } from '@/services/po'
import { usePr, usePrs } from '@/hooks/usePrs'
import { useVendor, useVendors } from '@/hooks/useVendors'
import type { ApiVendor } from '@/services/vendors'
import { useTaxCodes } from '@/hooks/useTaxCodes'
import { useAuthStore } from '@/stores/auth.store'
import { PaymentTermsField } from '@/components/po/PaymentTermsField'
import { formatPaymentTerms } from '@/lib/paymentTerms'
import { ATTACHMENT_RULE, partitionUploads } from '@/lib/uploadLimits'
import { rememberSubmitFailure } from '@/lib/submitFailure'

// PO lines can originate from a PR line — carry that source id so the backend
// can persist pr_line_id and keep the PO↔PR line link.
type PoDraftLine = PrLineItem & { prLineId?: string }

// Mirrors prAttachmentService.upload for the PO attachment endpoint (no shared
// service exists yet). Uploads a single file to POST /po/{id}/attachments.
async function uploadPoAttachment(poId: string, file: File): Promise<void> {
  const base = (import.meta.env.VITE_API_URL as string | undefined) || '/api/v1'
  const token = useAuthStore.getState().token
  const form = new FormData()
  form.append('file', file)
  const res = await fetch(`${base}/po/${poId}/attachments`, {
    method: 'POST',
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    body: form,
  })
  if (!res.ok) throw await attachmentFailure(res, 'upload', file.name)
}

const TYPE_LABELS: Record<number, string> = {
  1: 'Type 1 — Raw Mat./Packaging',
  2: 'Type 2 — Consumables',
  3: 'Type 3 — Spare Parts',
  4: 'Type 4 — Service',
  5: 'Type 5 — Fixed Asset',
  6: 'Type 6 — Project',
}

function defaultLine(): PrLineItem {
  return {
    id: crypto.randomUUID(),
    description: '',
    materialId: '',
    supplierItemId: '',
    qty: 1,
    unit: 'pcs',
    unitPrice: 0,
    lineTotal: 0,
    notes: '',
  }
}

export default function PoCreatePage() {
  const replaceTab = useReplaceTab(epmsRoutes)
  const [searchParams] = useSearchParams()
  const prId = searchParams.get('prId')

  const createPo = useCreatePo()
  const { data: config } = useConfig()
  const { data: linkedPrData } = usePr(prId ?? '')
  // Linked PR selector (PRD §3.12.1; ISS-0087): the approved PRs no PO has been
  // raised from yet — one PR, one PO — exactly where a PR's Create PO button
  // is shown. Picking one opens this page as /po/new?prId=…, the same path as
  // Create PO, so it is pre-filled by the same code (PO-002); "None" opens a
  // blank New PO.
  const navigate = useNavigate()
  const { data: linkablePrsData } = usePrs({ status: 'approved', has_po: false })
  const linkablePrs = linkablePrsData?.items ?? []

  // Form state
  const [title, setTitle] = useState('')
  const [selectedVendor, setSelectedVendor] = useState<ApiVendor | null>(null)
  // PRD §3.12.1: payment terms default from the vendor and can be changed
  // (ISS-0087). Re-defaulted each time a different vendor is picked.
  const [paymentTerms, setPaymentTerms] = useState('')
  // Keyed on the terms too: a vendor pre-filled from a PR is first a stub
  // (id + name) and gets its terms only once the vendor record loads (ISS-0234).
  useEffect(() => {
    if (selectedVendor?.payment_terms) setPaymentTerms(selectedVendor.payment_terms)
  }, [selectedVendor?.id, selectedVendor?.payment_terms]) // eslint-disable-line react-hooks/exhaustive-deps
  const [vendorQuery, setVendorQuery] = useState('')
  const [vendorOpen, setVendorOpen] = useState(false)
  const vendorAnchorRef = useRef<HTMLDivElement>(null)
  const vendorRect = useAnchorRect(vendorOpen, vendorAnchorRef)

  const { data: vendorsData } = useVendors({
    active_only: true,
    search: vendorQuery || undefined,
    page_size: 50,
  })
  const vendors = vendorsData?.items ?? []
  const [procurementType, setProcurementType] = useState<ProcurementType | null>(null)
  const [budgetCode, setBudgetCode] = useState('')
  const [currency, setCurrency] = useState<Currency>('CAD')
  const [taxRate, setTaxRate] = useState(0.13)
  const [taxCode, setTaxCode] = useState<string | null>(null)
  const taxCodes = useTaxCodes()
  const [expectedDelivery, setExpectedDelivery] = useState('')
  const [deliveryAddress, setDeliveryAddress] = useState('')
  const [notes, setNotes] = useState('')
  const [isPrepaid, setIsPrepaid] = useState(false)
  const [lineItems, setLineItems] = useState<PoDraftLine[]>([defaultLine()])
  const [lineErrors, setLineErrors] = useState<Record<string, { description?: string; qty?: string; unitPrice?: string }>>({})
  const [attachments, setAttachments] = useState<File[]>([])
  const [attachmentError, setAttachmentError] = useState<string | null>(null)
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [isSubmitting, setIsSubmitting] = useState(false)
  // Shown beside the buttons: the field errors sit far above them, so a
  // refused Submit looked like nothing happened (ISS-0267).
  const [submitError, setSubmitError] = useState<string | null>(null)

  useEffect(() => {
    if (config?.delivery_address) setDeliveryAddress(config.delivery_address)
  }, [config?.delivery_address])

  // Default-select the tax code matching the default rate (e.g. 13% → HST_ON)
  // once the MDM tax codes load, so a brand-new CAD PO records a code, not just
  // a bare rate. Only runs while nothing has been chosen yet.
  useEffect(() => {
    if (currency !== 'CAD' || taxCode || taxCodes.length === 0) return
    const match = taxCodes.find((c) => Number(c.rate) === taxRate) ?? taxCodes[0]
    if (match) { setTaxCode(match.code); setTaxRate(Number(match.rate)) }
  }, [taxCodes, currency]) // eslint-disable-line react-hooks/exhaustive-deps

  // The PR's vendor as a full record — its payment terms (PO-016 / §3.12.1,
  // ISS-0234) and whether it is still active (PO-006, ISS-0267). The vendor
  // list above holds active vendors only, and only the first page of them.
  const { data: prVendor } = useVendor(linkedPrData?.vendor_id ?? '')

  // Pre-fill from linked PR
  useEffect(() => {
    if (!prId) return
    const pr = linkedPrData
    if (!pr) return
    setTitle(pr.title)
    // `?? ''` because PrResponse types budget_code optional and the select is
    // a controlled input: undefined would flip it to uncontrolled mid-render.
    setBudgetCode(pr.budget_code ?? '')
    setProcurementType(pr.type)
    setIsPrepaid(pr.is_prepaid ?? false)
    if (pr.required_by) setExpectedDelivery(pr.required_by)
    setDeliveryAddress(pr.delivery_address || config?.delivery_address || '')
    setCurrency(pr.currency ?? 'CAD')
    setLineItems(pr.line_items.map((li) => {
      const qty = Number(li.qty)
      const unitPrice = Number(li.unit_price)
      return {
        id: crypto.randomUUID(),
        // Keep the source PR line id so it can be sent as pr_line_id on submit.
        prLineId: li.id,
        description: li.description,
        materialId: li.material_id ?? '',
        supplierItemId: li.supplier_item_id ?? '',
        qty,
        unit: li.unit,
        unitPrice,
        lineTotal: Math.round(qty * unitPrice * 100) / 100,
        notes: li.notes ?? '',
      }
    }))
    const vendor = (prVendor?.id === pr.vendor_id ? prVendor : undefined)
      ?? vendors.find((v) => v.id === pr.vendor_id)
    if (vendor) setSelectedVendor(vendor)
    else if (pr.vendor_id && pr.vendor_name) {
      // Vendor exists in DB but not yet in loaded vendor list — use real ID
      setSelectedVendor({ id: pr.vendor_id, code: '', name: pr.vendor_name })
    }
  }, [prId, linkedPrData])

  useEffect(() => {
    if (!prVendor || prVendor.id !== linkedPrData?.vendor_id) return
    // Only while the PR's vendor is still the chosen one (not picked over).
    setSelectedVendor((cur) => (cur && cur.id === prVendor.id ? prVendor : cur))
  }, [prVendor, linkedPrData?.vendor_id])
  const vendorInactive = selectedVendor?.is_active === false

  const filteredVendors = vendors

  const subtotal = lineItemsTotal(lineItems)
  // Tax only applies to CAD; all other currencies are 0%
  const effectiveTaxRate = currency === 'CAD' ? taxRate : 0
  const taxAmount = Math.round(subtotal * effectiveTaxRate * 100) / 100
  const total = subtotal + taxAmount

  const validate = (status: 'draft' | 'submitted'): boolean => {
    const e: Record<string, string> = {}
    if (!title.trim()) e.title = 'Title is required'
    if (!selectedVendor) e.vendor = 'Please select a vendor'
    else if (vendorInactive) e.vendor = `Vendor ${selectedVendor.name} is inactive. Choose another vendor.`
    if (selectedVendor && !paymentTerms) e.paymentTerms = 'Choose the payment terms'
    if (status === 'submitted' && !expectedDelivery) e.expectedDelivery = 'Expected delivery date is required'
    setErrors(e)
    return Object.keys(e).length === 0
  }

  // A refused click must be visible where it was made: say so by the buttons
  // and bring the first marked field into view.
  const showFieldErrors = () => {
    setSubmitError('Some fields need attention — see the fields marked in red above.')
    requestAnimationFrame(() => {
      document.querySelector('[data-po-create] .border-danger-solid, [data-po-create] .border-danger-400, [data-po-create] [aria-invalid="true"]')
        ?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
  }

  const handleSubmit = async (status: 'draft' | 'submitted') => {
    setSubmitError(null)
    {
      // A draft too: a described line without a price is refused (ISS-0387).
      const lineErrs = status === 'submitted' ? validateLineItems(lineItems) : draftLineErrors(lineItems)
      if (Object.keys(lineErrs).length > 0) {
        setLineErrors(lineErrs)
        showFieldErrors()
        return
      }
    }
    if (!validate(status)) { showFieldErrors(); return }

    setIsSubmitting(true)
    let newPo: Awaited<ReturnType<typeof createPo.mutateAsync>> | undefined
    try {
      newPo = await createPo.mutateAsync({
        title,
        type: procurementType ?? 2,
        vendor_id: selectedVendor!.id,
        payment_terms: paymentTerms || undefined,
        currency,
        tax_rate: effectiveTaxRate,
        tax_code: effectiveTaxRate > 0 ? taxCode ?? undefined : null,
        expected_delivery: expectedDelivery || undefined,
        // Blank = the company address (PO-007); the server does the same.
        delivery_address: deliveryAddress.trim() || config?.delivery_address || undefined,
        notes: notes || undefined,
        is_prepaid: isPrepaid,
        pr_id: prId ?? undefined,
        budget_code: budgetCode || undefined,
        // Filter out blank-description lines — backend requires description
        // min_length=1, so an untouched seed line would 422 on draft save.
        line_items: lineItems
          .filter((item) => item.description.trim())
          .map((item) => ({
            description: item.description,
            material_id: item.materialId || undefined,
            supplier_item_id: item.supplierItemId || undefined,
            pr_line_id: item.prLineId || undefined,
            qty: item.qty,
            unit: item.unit,
            unit_price: item.unitPrice,
            notes: item.notes || undefined,
          })),
      })
      const created = newPo
      // Upload locally-collected attachments now that the PO has an id.
      await Promise.all(attachments.map((f) => uploadPoAttachment(created.id, f)))
      if (status === 'submitted') {
        await poService.action(created.id, { action: 'submit' })
      }
      replaceTab(`/po/${created.id}`)
    } catch (err) {
      // As New PR does (ISS-0166): once the PO exists it is a draft — go to it
      // with the reason rather than stay here, where each click would save
      // another draft. Before that, the form stays and says why.
      const message = errorText(err, 'The purchase order could not be saved', (e) => e instanceof Error)
      if (newPo) {
        rememberSubmitFailure(newPo.id, `Saved as a draft but not submitted: ${message}`)
        replaceTab(`/po/${newPo.id}/edit`)
      } else {
        setSubmitError(message)
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  const handleFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    // Checked when picked: the document is saved before its files are sent,
    // so a refused file would otherwise be found missing only afterwards.
    const { ok, problems } = partitionUploads(Array.from(e.target.files ?? []), ATTACHMENT_RULE)
    setAttachmentError(problems.length ? problems.join(' ') : null)
    setAttachments((prev) => [...prev, ...ok])
    e.target.value = ''
  }

  const linkedPr = linkedPrData

  return (
    <div className="flex flex-col gap-6">
      {/* Page header */}
      <div className="flex items-center gap-3">
        <Link to="/po">
          <IconButton label="Back" variant="ghost" size="icon-sm" icon={<ArrowLeft className="h-4 w-4" />} />
        </Link>
        <div>
          <PageTitle>New Purchase Order</PageTitle>
          {linkedPr && (
            <PageDescription>
              Pre-filled from{' '}
              <Link to={`/pr/${prId}`} className="text-primary-600 hover:underline">
                {linkedPr.number}
              </Link>
            </PageDescription>
          )}
        </div>
      </div>

      <div data-po-create className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Main form */}
        <div className="lg:col-span-9 flex flex-col gap-6">

          {/* Basic Details */}
          <div className="rounded-xl bg-surface shadow-sm p-6 flex flex-col gap-5">
            <h2 className="text-base font-semibold text-fg">Order Details</h2>

            <FormField label="Linked PR" htmlFor="linkedPr" hint="Optional. Pre-fills the vendor, lines, budget code and other fields from the PR.">
              <Select
                id="linkedPr"
                value={prId ?? ''}
                onChange={(e) => navigate(e.target.value ? `/po/new?prId=${e.target.value}` : '/po/new')}
                className="w-full"
              >
                <option value="">None</option>
                {prId && linkedPrData && !linkablePrs.some((p) => p.id === prId) && (
                  <option value={prId}>{linkedPrData.number} — {linkedPrData.title}</option>
                )}
                {linkablePrs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.number} — {p.title}{p.vendor_name ? ` (${p.vendor_name})` : ''}
                  </option>
                ))}
              </Select>
            </FormField>

            {/* Title */}
            <FormField label="PO Title / Description" required htmlFor="title" error={errors.title}>
              <Input
                id="title"
                placeholder="Brief description of this purchase order"
                value={title}
                onChange={(e) => { setTitle(e.target.value); setErrors((p) => ({ ...p, title: '' })) }}
                error={!!errors.title}
              />
            </FormField>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              {/* Vendor */}
              <div className="flex flex-col gap-1.5">
                <label className="text-sm font-medium text-fg-secondary">
                  Vendor <span className="text-danger-fg">*</span>
                </label>
                <div className="relative" ref={vendorAnchorRef}>
                  <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-muted" />
                  <Input
                    type="text"
                    placeholder="Search vendor by name or code…"
                    value={selectedVendor ? selectedVendor.name : vendorQuery}
                    onFocus={() => { setVendorOpen(true); if (selectedVendor) setVendorQuery('') }}
                    onChange={(e) => { setVendorQuery(e.target.value); setSelectedVendor(null); setVendorOpen(true); setErrors((p) => ({ ...p, vendor: '' })) }}
                    error={!!errors.vendor} className="pl-9 pr-3"
                  />
                  {selectedVendor && (
                    <IconButton variant="subtle" size="icon-xs" label="Clear"
                      type="button"
                      onClick={() => { setSelectedVendor(null); setVendorQuery('') }}
                      className="absolute right-1.5 top-1/2 -translate-y-1/2"
                      icon={<X className="h-3.5 w-3.5" />}
                    />
                  )}
                  {vendorOpen && !selectedVendor && vendorRect && (
                    <>
                      <DropdownPortal anchorRect={vendorRect} onClose={() => setVendorOpen(false)}>
                        {filteredVendors.map((v) => (
                          <MenuItem
                            key={v.id}
                            type="button"
                            onClick={() => { setSelectedVendor(v); setVendorOpen(false); setVendorQuery(''); setErrors((p) => ({ ...p, vendor: '' })) }}
                          >
                            <Badge className="font-mono">{v.code}</Badge>
                            {v.name}
                          </MenuItem>
                        ))}
                        {filteredVendors.length === 0 && (
                          <p className="px-3 py-2 text-sm text-fg-muted">No vendors found</p>
                        )}
                      </DropdownPortal>
                    </>
                  )}
                </div>
                {/* A vendor prefilled from the PR may not be in the loaded page of the
                    list, so its code is unknown — no empty "()" (ISS-0183). */}
                {selectedVendor && !vendorInactive && <p className="text-xs text-success-fg"><Check aria-hidden className="mr-1 inline h-3 w-3 -mt-0.5" />{selectedVendor.name}{selectedVendor.code ? ` (${selectedVendor.code})` : ''}</p>}
                {/* PO-006: a vendor deactivated after the PR was raised still
                    comes in with it — say so before anyone tries to submit. */}
                {vendorInactive && !errors.vendor && (
                  <p role="alert" className="text-xs text-danger-fg">
                    Vendor {selectedVendor.name} is inactive. Choose another vendor.
                  </p>
                )}
                {errors.vendor && <p className="text-xs text-danger-fg">{errors.vendor}</p>}
              </div>

              {/* Procurement Type */}
              <div className="flex flex-col gap-1.5">
                <label className="text-sm font-medium text-fg-secondary">Procurement Type</label>
                <Select
                  value={procurementType ?? ''}
                  onChange={(e) => setProcurementType(e.target.value ? Number(e.target.value) as ProcurementType : null)}
                >
                  <option value="">Select type…</option>
                  {/* No Type 1: raw material / packaging POs are mirrored from NC,
                      never created here (EPMS §3.12.1, ISS-0420 A2). It is listed
                      only when an older Type 1 PR already set it. */}
                  {(procurementType === 1 ? [1, 2, 3, 4, 5, 6] : [2, 3, 4, 5, 6]).map((t) => (
                    <option key={t} value={t}>{TYPE_LABELS[t]}</option>
                  ))}
                </Select>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2">
              {/* Budget Code */}
              <FormField label="Budget Code" htmlFor="budgetCode">
                <BudgetAccountSelect
                  id="budgetCode"
                  value={budgetCode}
                  onChange={setBudgetCode}
                />
              </FormField>

              {/* Expected Delivery */}
              <div className="flex flex-col gap-1.5">
                <label className="text-sm font-medium text-fg-secondary">
                  Expected Delivery Date <span className="text-danger-fg">*</span>
                </label>
                <div className="relative">
                  <Calendar className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-muted pointer-events-none" />
                  <Input
                    type="date"
                    value={expectedDelivery}
                    onChange={(e) => { setExpectedDelivery(e.target.value); setErrors((p) => ({ ...p, expectedDelivery: '' })) }}
                    error={!!errors.expectedDelivery} className="pl-9 pr-3"
                  />
                </div>
                {errors.expectedDelivery && <p className="text-xs text-danger-fg">{errors.expectedDelivery}</p>}
              </div>
            </div>

            {/* Payment terms — PRD §3.12.1 (ISS-0087) */}
            <FormField label="Payment Terms" htmlFor="paymentTerms">
              <PaymentTermsField
                value={paymentTerms}
                onChange={(t) => { setPaymentTerms(t); setErrors((p) => ({ ...p, paymentTerms: '' })) }}
                invalid={!!errors.paymentTerms}
                hint={errors.paymentTerms || (selectedVendor?.payment_terms
                  ? `Vendor's terms: ${formatPaymentTerms(selectedVendor.payment_terms)}` : null)}
              />
            </FormField>

            {/* Delivery Address */}
            <FormField
              label="Delivery Address / Location"
              htmlFor="deliveryAddress"
              // Value, placeholder and hint were the same address three times,
              // so a cleared field still looked filled (ISS-0452 D, ISS-0453).
              // The placeholder is an example; the hint says what blank means.
              hint={deliveryAddress.trim() ? undefined
                : config?.delivery_address ? `Left blank: the company address (${config.delivery_address}) is used.`
                  : 'Left blank: no address is printed until one is set in Company Settings.'}
            >
              <Input
                id="deliveryAddress"
                placeholder="e.g. Loading dock B, Technical Warehouse"
                value={deliveryAddress}
                onChange={(e) => setDeliveryAddress(e.target.value)}
              />
            </FormField>
          </div>
        </div>

        {/* Line Items — across the full page width (under the sidebar too) so
            its columns are not squeezed and the placeholders are not cut, as
            on New PR (ISS-0306). */}
        <div className="lg:col-span-12 rounded-xl bg-surface shadow-sm p-6">
          <PrLineItems
            procurementType={procurementType}
            items={lineItems}
            onChange={setLineItems}
            errors={lineErrors}
            currency={currency}
          />
        </div>

        <div className="lg:col-span-9 flex flex-col gap-6">
          {/* Currency, Tax & Total */}
          <div className="rounded-xl bg-surface shadow-sm p-6 flex flex-col gap-4">
            <div className="flex items-center gap-2">
              <Receipt className="h-4 w-4 text-fg-muted" />
              <h2 className="text-base font-semibold text-fg">Currency, Tax &amp; Total</h2>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              {/* Currency */}
              <div className="flex flex-col gap-1.5">
                <label className="text-sm font-medium text-fg-secondary">Currency <span className="text-danger-fg">*</span></label>
                <Select
                  value={currency}
                  onChange={(e) => {
                    const c = e.target.value as Currency
                    setCurrency(c)
                    if (c !== 'CAD') { setTaxRate(0); setTaxCode(null) }
                    else setTaxRate(0.13)
                  }}
                >
                  {enabledCurrencyOptions(config, currency).map((c) => (
                    <option key={c.value} value={c.value}>{c.value} — {c.label}</option>
                  ))}
                </Select>
              </div>

              {/* Tax — from Finance Tax Settings (mdm-api), only enabled for CAD */}
              <div className="flex flex-col gap-1.5">
                <label className={cn('text-sm font-medium', currency === 'CAD' ? 'text-fg-secondary' : 'text-fg-muted')}>Tax</label>
                {currency === 'CAD' ? (
                  <Select
                    value={taxCode ?? ''}
                    onChange={(e) => {
                      const c = taxCodes.find((tc) => tc.code === e.target.value)
                      setTaxCode(c?.code ?? null)
                      setTaxRate(c ? Number(c.rate) : 0)
                    }}
                  >
                    {taxCodes.length === 0 && <option value="">Loading tax codes…</option>}
                    {taxCodes.map((c) => (
                      <option key={c.code} value={c.code}>
                        {+(Number(c.rate) * 100).toFixed(3)}% — {c.name}
                      </option>
                    ))}
                  </Select>
                ) : (
                  <div className="flex h-10 items-center rounded-md border border-line bg-surface-sunken px-3 text-sm text-fg-muted">
                    0% — Not applicable for {currency}
                  </div>
                )}
              </div>
            </div>

            <div className="rounded-lg border border-line bg-surface-subtle px-5 py-4 flex flex-col gap-2 max-w-xs ml-auto w-full">
              <div className="flex justify-between text-sm text-fg-secondary">
                <span>Subtotal</span>
                <span className="amount">{formatAmount(subtotal, currency)}</span>
              </div>
              <div className="flex justify-between text-sm text-fg-secondary">
                <span>Tax ({Math.round(effectiveTaxRate * 100)}%)</span>
                <span className="amount">{formatAmount(taxAmount, currency)}</span>
              </div>
              <div className="border-t border-line mt-1 pt-2 flex justify-between">
                <span className="text-sm font-semibold text-fg">Total ({currency})</span>
                <span className={cn('amount text-base font-semibold', total > 0 ? 'text-fg' : 'text-fg-muted')}>
                  {formatAmount(total, currency)}
                </span>
              </div>
            </div>
          </div>

          {/* Terms & Notes */}
          <div className="rounded-xl bg-surface shadow-sm p-6 flex flex-col gap-4">
            <h2 className="text-base font-semibold text-fg">Terms &amp; Notes</h2>
            <FormField label="Buyer Notes / Terms &amp; Conditions" htmlFor="notes">
              <Textarea
                id="notes"
                rows={3}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Payment terms, delivery instructions, special conditions…"
                className="w-full resize-none"
              />
            </FormField>

            {/* Prepayment Required */}
            <div className="flex items-center gap-2">
              <Checkbox
                id="prepayment-po"
                checked={isPrepaid}
                onChange={(e) => setIsPrepaid(e.target.checked)}
              />
              <label htmlFor="prepayment-po" className="text-sm text-fg-secondary cursor-pointer">
                Prepayment Required
              </label>
            </div>

            {/* Attachments */}
            <div className="flex flex-col gap-2">
              <label className="text-sm font-medium text-fg-secondary">Supporting Documents</label>
              <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed border-line-strong bg-surface-subtle py-6 text-center transition-colors hover:border-primary-400 hover:bg-primary-50">
                <Upload className="h-6 w-6 text-fg-muted" />
                <span className="text-sm text-fg-muted">Drag &amp; drop or click to upload</span>
                <span className="text-xs text-fg-muted">{ATTACHMENT_RULE.hint}</span>
                <FileInput multiple accept={ATTACHMENT_RULE.accept} className="hidden" onChange={handleFileInput} />
              </label>
              {attachmentError && <p role="alert" className="text-xs text-danger-fg">{attachmentError}</p>}
              {attachments.length > 0 && (
                <ul className="flex flex-col gap-1.5">
                  {attachments.map((f, i) => (
                    <Card inset as="li" className="flex items-center justify-between px-3 py-2 text-sm" key={i}>
                      <span className="flex items-center gap-2 text-fg-secondary">
                        <Upload className="h-3.5 w-3.5 text-fg-muted" />
                        {f.name}
                        <span className="text-fg-muted">({formatBytes(f.size)})</span>
                      </span>
                      <IconButton variant="danger-ghost" size="icon-xs" label="Remove"
                        type="button"
                        onClick={() => setAttachments((a) => a.filter((_, j) => j !== i))}
                        icon={<X className="h-3.5 w-3.5" />}
                      />
                    </Card>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {/* Footer actions */}
          <div className="flex items-center justify-between rounded-xl bg-surface shadow-sm px-6 py-4">
            <Link to="/po">
              <Button variant="ghost">Cancel</Button>
            </Link>
            {submitError && (
              <p role="alert" className="flex-1 mx-4 text-sm text-danger-fg">{submitError}</p>
            )}
            <div data-assistant-clear className="flex items-center gap-3">
              <Button
                variant="secondary"
                onClick={() => handleSubmit('draft')}
                disabled={isSubmitting}
              >
                Save as Draft
              </Button>
              <Button
                onClick={() => handleSubmit('submitted')}
                disabled={isSubmitting}
              >
                {isSubmitting ? 'Submitting…' : 'Submit for Approval'}
              </Button>
            </div>
          </div>
        </div>

        {/* Sidebar — Tips; placed in the first row beside the main column, so
            the full-width Line Items card can run under it. */}
        <div className="lg:col-span-3 lg:col-start-10 lg:row-start-1 flex flex-col gap-4">
          <div className="rounded-xl bg-surface shadow-sm p-5 sticky top-6">
            <h3 className="text-sm font-semibold text-fg-secondary mb-3">Tips</h3>
            <ul className="flex flex-col gap-2.5 text-xs text-fg-muted leading-relaxed">
              <li>• Tax rate defaults to 13% HST. Adjust for your province or for tax-exempt purchases.</li>
              <li>• Line items are pre-filled from the PR when linked — adjust quantities or prices if negotiated differently.</li>
              <li>• Delivery address defaults to the company address (from the PR when one is linked). Change it here if this order goes elsewhere.</li>
              <li>• Attach vendor quotes, SOWs, or contracts before submitting for approval.</li>
              <li>• After approval, use <strong>Place Order</strong> to send the official order to the vendor.</li>
            </ul>

            {linkedPr && (
              <div className="mt-4 border-t border-line-subtle pt-4">
                <p className="text-xs font-medium text-fg-muted mb-2">Linked PR</p>
                <Link
                  to={`/pr/${prId}`}
                  className="flex items-center gap-2 rounded-lg border border-line bg-surface-subtle px-3 py-2 text-xs text-primary-700 hover:bg-primary-50 transition-colors"
                >
                  <span className="font-mono">{linkedPr.number}</span>
                  <span className="text-fg-muted">→</span>
                  <span className="truncate">{linkedPr.title}</span>
                </Link>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
