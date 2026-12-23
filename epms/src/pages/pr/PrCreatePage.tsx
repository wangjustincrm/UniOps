import { useState, useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { IconButton, PageTitle, useReplaceTab, Checkbox, FileInput, Select, Textarea, MenuItem, Badge, Card, usePickerKeys, errorText } from '@uniops/shell'
import { epmsRoutes } from '@/app/routes'
import { useForm } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { z } from 'zod'
import { ArrowLeft, Upload, X, Search, Check, Paperclip } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { FormField } from '@/components/ui/form-field'
import { DropdownPortal, useAnchorRect } from '@/components/ui/DropdownPortal'
import { ProcurementTypeSelector } from '@/components/pr/ProcurementTypeSelector'
import { BudgetBalanceWidget, OverBudgetWarning } from '@/components/pr/BudgetBalanceWidget'
import { PrLineItems, lineItemsTotal, validateLineItems } from '@/components/pr/PrLineItems'
import { NO_PRICE_AT_ALL, draftLineErrors, lineErrorsSummary } from '@/components/pr/linePrice'
import { budgetAccountError, requiresBudgetAccount, budgetCheckPayload } from '@/lib/prBudget'
import { rememberSubmitFailure } from '@/lib/submitFailure'
import { useAuthStore } from '@/stores/auth.store'
import { useConfig } from '@/hooks/useConfig'
import { useBudgetOverview, useFactors, useBalance } from '@/hooks/useBudget'
import { useCostCenters } from '@/hooks/useCostCenters'
import { useDepartments } from '@/hooks/useDepartments'
import { useCreatePr, usePr } from '@/hooks/usePrs'
import { prService } from '@/services/pr'
import { api } from '@/lib/api'
import { prAttachmentService } from '@/services/prAttachments'
import { useVendors } from '@/hooks/useVendors'
import { userService, type ApiUserBrief } from '@/services/users'
import type { ApiVendor } from '@/services/vendors'
import type { ProcurementType, PrLineItem, Currency } from '@/types'
import { enabledCurrencyOptions } from '@/lib/currencies'
import { ATTACHMENT_RULE, partitionUploads } from '@/lib/uploadLimits'
import { formatBytes, todayISO } from '@/lib/utils'

const prSchema = z.object({
  title: z.string().min(3, 'Title is required'),
  procurementType: z.number().min(1).max(6, 'Please select a procurement type'),
  vendorSearch: z.string().optional(),
  vendorId: z.string().optional(),
  budgetL1: z.string().optional(),
  budgetL2: z.string().optional(),
  justification: z.string().optional(),
  fixedAssetId: z.string().optional(),
  projectCode: z.string().optional(),
  serviceCompletionDate: z.string().optional(),
  prepaymentRequired: z.boolean().default(false),
  deliveryAddress: z.string().optional(),
  requiredBy: z.string().min(1, 'Required by date is needed'),
  notes: z.string().optional(),
}).superRefine((v, ctx) => {
  // Service (4) / Project-Related (6) both run the service GR flow, and the
  // completion date is what app/tasks/service_gr_due.py scans to nudge the
  // requester. The field has always rendered with a required asterisk; this is
  // the rule that finally makes the asterisk true. The server enforces the same
  // pair on submit.
  if ((v.procurementType === 4 || v.procurementType === 6) && !v.serviceCompletionDate) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['serviceCompletionDate'],
      message: 'Expected completion date is required',
    })
  }
  // Type 5's Fixed Asset ID and type 6's Project Code were in the same state
  // the completion date was: rendered with a required asterisk, .optional()
  // here, unchecked server-side. The asset id had it worse — it was never in
  // the submit payload at all, so the value was collected and discarded. The
  // server enforces both on submit (doc_preflight.pr_submit_checks).
  if (v.procurementType === 5 && !v.fixedAssetId?.trim()) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['fixedAssetId'],
      message: 'Fixed Asset ID is required',
    })
  }
  if (v.procurementType === 6 && !v.projectCode?.trim()) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['projectCode'],
      message: 'Project No. is required',
    })
  }
})

type PrForm = z.infer<typeof prSchema>

// Service (4) and Project-Related (6): the pair that runs the service GR flow,
// carries a completion date, and now names an owner. Same set as
// epms-api app/schemas/gr.py SERVICE_TYPES.
function isServiceType(t: number | null): boolean {
  return t === 4 || t === 6
}

function defaultLine(): PrLineItem {
  return { id: crypto.randomUUID(), description: '', materialId: '', qty: 1, unit: 'pcs', unitPrice: 0, lineTotal: 0, notes: '' }
}

// Budget figures (annual_budget/committed/actual_spent) are per cost-center +
// fiscal year — they live behind /balance, not on the shared catalog account.
/** The plant's calendar year (company time zone), read when used. */
const currentFiscalYear = () => Number(todayISO().slice(0, 4))

export default function PrCreatePage() {
  const replaceTab = useReplaceTab(epmsRoutes)
  const { user } = useAuthStore()
  const { data: config } = useConfig()
  const { data: budgetData } = useBudgetOverview()
  const [selectedDepartmentId, setSelectedDepartmentId] = useState<string | undefined>(user?.department_id ?? undefined)
  const { data: departmentsData } = useDepartments()
  const departments = (departmentsData?.items ?? []).filter((d) => d.is_active)
  const { data: costCentersData } = useCostCenters({
    department_id: selectedDepartmentId,
    active_only: true,
  })

  const l1Groups = budgetData?.l1_groups ?? []
  const budgetAccounts = budgetData?.accounts ?? []
  const costCenters = costCentersData ?? []

  const [selectedType, setSelectedType] = useState<ProcurementType | null>(null)
  const [selectedCostCenter, setSelectedCostCenter] = useState('')
  const [selectedCostCenterId, setSelectedCostCenterId] = useState<string | undefined>(undefined)
  // L1 catalog is shared across all cost centers (budget refactor: no cost_center on L1).
  // Show every active L1 once a cost center is chosen — the CC scopes the budget/plan,
  // not the catalog. (Filtering by a now-nonexistent cost_center_code left this empty.)
  const ccL1Groups = selectedCostCenter
    ? l1Groups.filter((l) => l.is_active)
    : []
  // L2 accounts scoped to the selected L1 (use nested accounts from L1, avoids missing l1_code field)
  const [selectedL1Obj, setSelectedL1Obj] = useState<(typeof ccL1Groups)[number] | null>(null)
  const [vendorQuery, setVendorQuery] = useState('')
  const [vendorOpen, setVendorOpen] = useState(false)
  const vendorAnchorRef = useRef<HTMLDivElement>(null)
  const vendorRect = useAnchorRect(vendorOpen, vendorAnchorRef)
  const [selectedVendor, setSelectedVendor] = useState<ApiVendor | null>(null)
  const [vendorError, setVendorError] = useState<string | null>(null)
  // Service/Project Owner combo box — who confirms the service was delivered.
  // Defaults to the requester (the effect below), adjustable from there; only
  // rendered for types 4 and 6. Same directory search as the Agreement owner
  // picker.
  //
  // It can never end up EMPTY. `selectedOwner` is the committed value and
  // `ownerQuery` is only the search text while the list is open — closing
  // without picking restores the committed name rather than blanking the
  // field, and there is no clear button. A combo box that can be emptied would
  // silently mean "the requester" server-side, which is the right fallback but
  // the wrong thing to show a person filling in a form.
  const ownerAnchorRef = useRef<HTMLDivElement>(null)
  const [ownerOpen, setOwnerOpen] = useState(false)
  const ownerRect = useAnchorRect(ownerOpen, ownerAnchorRef)
  const [ownerQuery, setOwnerQuery] = useState('')
  const [selectedOwner, setSelectedOwner] = useState<ApiUserBrief | null>(null)
  const { data: ownersData, isFetching: ownersFetching } = useQuery({
    queryKey: ['users', 'directory', ownerQuery],
    queryFn: () => userService.directory({ search: ownerQuery || undefined }),
    enabled: ownerOpen,
    staleTime: 30_000,
  })
  const owners = ownersData?.items ?? []
  const [selectedL1, setSelectedL1] = useState('')
  const [selectedL2, setSelectedL2] = useState('')
  // Only active accounts are selectable; keep the current selection even if it went inactive.
  // (Declared after selectedL2 so it isn't referenced before initialization.)
  const ccL2Accounts = (selectedL1Obj?.accounts ?? []).filter((a) => a.is_active || a.code === selectedL2)
  const [factorCombo, setFactorCombo] = useState<Record<string, string>>({})
  const [factorComboError, setFactorComboError] = useState<string | null>(null)
  const [departmentError, setDepartmentError] = useState<string | null>(null)
  const [budgetError, setBudgetError] = useState<string | null>(null)
  const [attachments, setAttachments] = useState<File[]>([])
  const [attachmentError, setAttachmentError] = useState<string | null>(null)
  const [currency, setCurrency] = useState<Currency>('CAD')
  const [lineItems, setLineItems] = useState<PrLineItem[]>([defaultLine()])
  const [lineErrors, setLineErrors] = useState<Record<string, { description?: string; qty?: string; unitPrice?: string }>>({})
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)

  const createPr = useCreatePr()

  const [searchParams] = useSearchParams()
  const copyFromId = searchParams.get('copyFrom') ?? ''
  const { data: sourcePr } = usePr(copyFromId)
  const [copyFilled, setCopyFilled] = useState(false)
  const [copyVendorId, setCopyVendorId] = useState<string | null>(null)
  // Copy carries the source PR's department (ISS-0100). It is set first, on
  // its own: the cost centres are listed per department, so the copied cost
  // centre and budget account are only filled in once that list has loaded —
  // otherwise picking the department afterwards would clear them again.
  const [copyDeptApplied, setCopyDeptApplied] = useState(false)
  const [copyDeptNote, setCopyDeptNote] = useState<string | null>(null)
  // Copying a PR whose vendor was deactivated since: the name is not left in
  // the field as if chosen (VND-002, ISS-0400).
  const [copyVendorNote, setCopyVendorNote] = useState<string | null>(null)

  const { data: vendorsData, isFetching: vendorsFetching } = useVendors({
    active_only: true,
    search: vendorQuery || undefined,
    page_size: 50,
  })
  const vendors = vendorsData?.items ?? []

  const {
    register,
    handleSubmit,
    getValues,
    setValue,
    setError,
    watch,
    formState: { errors },
  } = useForm<PrForm>({
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    resolver: zodResolver(prSchema) as any,
    defaultValues: {
      deliveryAddress: '',
    },
  })

  useEffect(() => {
    if (config?.delivery_address) {
      setValue('deliveryAddress', config.delivery_address)
    }
  }, [config?.delivery_address, setValue])

  useEffect(() => {
    if (!sourcePr || copyDeptApplied || !departmentsData) return
    if (sourcePr.department_id) {
      if (departments.some((d) => d.id === sourcePr.department_id)) {
        setSelectedDepartmentId(sourcePr.department_id)
      } else {
        setCopyDeptNote(
          `The department of ${sourcePr.number}${sourcePr.department_name ? ` (${sourcePr.department_name})` : ''} is no longer active — choose a department.`,
        )
      }
    }
    setCopyDeptApplied(true)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourcePr, copyDeptApplied, departmentsData])

  useEffect(() => {
    if (!sourcePr || copyFilled || !copyDeptApplied) return
    if (!vendorsData || !costCentersData || !budgetData) return

    setSelectedType(sourcePr.type as ProcurementType)
    setValue('title', `Copy of ${sourcePr.title}`)
    setValue('notes', sourcePr.notes ?? '')
    setValue('deliveryAddress', sourcePr.delivery_address ?? config?.delivery_address ?? '')
    setValue('prepaymentRequired', sourcePr.is_prepaid)
    if (sourcePr.project_code) setValue('projectCode', sourcePr.project_code)
    if (sourcePr.fixed_asset_id) setValue('fixedAssetId', sourcePr.fixed_asset_id)
    setCurrency(sourcePr.currency as Currency)

    if (sourcePr.line_items.length > 0) {
      setLineItems(
        sourcePr.line_items.map((item) => ({
          id: crypto.randomUUID(),
          description: item.description,
          materialId: item.material_id ?? '',
          supplierItemId: item.supplier_item_id ?? '',
          qty: Number(item.qty),
          unit: item.unit,
          unitPrice: Number(item.unit_price),
          lineTotal: Number(item.line_total),
          notes: item.notes ?? '',
        }))
      )
    }

    if (sourcePr.vendor_id) {
      setCopyVendorId(sourcePr.vendor_id)
      setVendorQuery(sourcePr.vendor_name ?? '')
    }

    if (sourcePr.cost_center_id) {
      const cc = costCentersData.find((c) => c.id === sourcePr.cost_center_id)
      if (cc) {
        setSelectedCostCenter(cc.code)
        setSelectedCostCenterId(cc.id)
        if (sourcePr.budget_code) {
          setSelectedL2(sourcePr.budget_code)
          // L1 catalog is global — search all L1 groups for the one holding this account.
          const ccL1 = budgetData.l1_groups ?? []
          for (const l1 of ccL1) {
            if ((l1.accounts ?? []).some((a: { code: string }) => a.code === sourcePr.budget_code)) {
              setSelectedL1(l1.code)
              setSelectedL1Obj(l1)
              break
            }
          }
        }
      }
    }

    setCopyFilled(true)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourcePr, copyFilled, copyDeptApplied, vendorsData, costCentersData, budgetData])

  const estimatedAmount = lineItemsTotal(lineItems)
  // Look up from ccL2Accounts (already scoped to the selected CC + L1) to avoid matching a
  // same-code account from a different cost center that may have a different budget value.
  const selectedBudgetAccount = selectedL2 ? (ccL2Accounts.find((a) => a.code === selectedL2) ?? null) : null
  // Fetch factors for the selected account; only fires when the account has decomposition enabled.
  const factorsAccountId =
    selectedBudgetAccount && selectedBudgetAccount.decomposition_enabled
      ? selectedBudgetAccount.id
      : null
  const { data: accountFactorsRaw = [] } = useFactors(factorsAccountId)
  const accountFactors = accountFactorsRaw.filter((f) => f.is_active)
  // Reset the factor combo when the user switches account.
  useEffect(() => {
    setFactorCombo({})
    setFactorComboError(null)
  }, [selectedBudgetAccount?.id])
  // Budget figures come from /balance (scoped to the chosen cost center + account),
  // NOT the catalog account — the catalog carries no annual_budget/committed/actual_spent.
  const { data: budgetBalance } = useBalance(
    selectedCostCenterId && selectedL2
      ? { cost_center_id: selectedCostCenterId, fiscal_year: currentFiscalYear(), account_code: selectedL2 }
      : null,
  )
  const annualBudget = Number(budgetBalance?.annual_budget ?? 0)
  const committed    = Number(budgetBalance?.committed ?? 0)
  const actualSpent  = Number(budgetBalance?.actual_spent ?? 0)
  const available = annualBudget - committed - actualSpent
  // Local /balance subtraction — kept for the "available" display and as a
  // fallback if the authoritative budget-check call hasn't answered / errored.
  const localOverBudget = selectedBudgetAccount ? estimatedAmount > available && estimatedAmount > 0 : false
  // Authoritative over-budget decision: ask the backend the same question it
  // will answer at persist time, so the UI gate (hard-block / justification)
  // matches what the server stores. Falls back to the local calc on error.
  const budgetCheckEnabled = Boolean(
    selectedBudgetAccount && selectedCostCenterId && selectedL2 && estimatedAmount > 0,
  )
  const { data: budgetCheck, isError: budgetCheckError } = useQuery({
    queryKey: [
      'pr-budget-check',
      selectedCostCenterId,
      user?.department_id,
      selectedL2,
      factorCombo,
      getValues('projectCode') || null,
      estimatedAmount,
    ],
    queryFn: () => {
      // `enabled` already guarantees both, so this never throws today. It is
      // here because the failure it guards against is silent: the server reads
      // a missing cost_center_id exactly as it reads a missing budget_code —
      // `return False, None`, i.e. "not over budget" — so loosening the enabled
      // condition later would not break this call, it would quietly make every
      // answer a false negative. Which is the bug this whole payload exists to
      // have fixed. Fail loudly instead.
      if (!selectedCostCenterId || !selectedL2) {
        throw new Error('budget-check needs both a cost center and a budget account')
      }
      return api.post<{ over_budget: boolean; available: string }>(
        '/pr/budget-check',
        budgetCheckPayload({
          costCenterId: selectedCostCenterId,
          budgetCode: selectedL2,
          amount: estimatedAmount,
          departmentId: user?.department_id,
          factorCombo: accountFactors.length > 0 ? factorCombo : undefined,
          projectCode: getValues('projectCode'),
        }),
      )
    },
    enabled: budgetCheckEnabled,
  })
  const isOverBudget = selectedBudgetAccount
    ? (budgetCheck && !budgetCheckError ? budgetCheck.over_budget : localOverBudget)
    : false
  // Over-Budget Approval Mode (single source of truth = Admin → Budget Config)
  const overBudgetMode = config?.budget_admin_config?.over_budget_mode ?? 'fm_gm_opm'
  const isHardBlock = isOverBudget && overBudgetMode === 'hard_block'

  const filteredVendors = vendors

  // Enter in the vendor / owner search picks the highlighted match, arrows move
  // it (ISS-0336). Nothing is picked while a search is still loading.
  const vendorKeys = usePickerKeys(filteredVendors, (v) => {
    setSelectedVendor(v); setVendorOpen(false); setVendorQuery(''); setVendorError(null)
  }, {
    open: vendorOpen && !selectedVendor && !vendorsFetching,
    // Nothing typed yet: Enter closes the list and picks nothing, so an empty
    // field never silently takes the first vendor of the whole list.
    arrowsFirst: !vendorQuery.trim(),
    onOpen: () => { setVendorOpen(true); if (selectedVendor) setVendorQuery('') },
    onClose: () => setVendorOpen(false),
  })
  const ownerKeys = usePickerKeys(owners, (u) => {
    setSelectedOwner(u); setOwnerOpen(false); setOwnerQuery('')
  }, {
    open: ownerOpen && !ownersFetching,
    // Nothing typed yet: Enter keeps the current owner instead of replacing it
    // with the first person in the directory.
    arrowsFirst: !ownerQuery.trim(),
    onOpen: () => { setOwnerOpen(true); setOwnerQuery('') },
    onClose: () => { setOwnerOpen(false); setOwnerQuery('') },
  })

  const onSubmit = async (data: unknown) => {
    const formData = data as { title: string; requiredBy: string; deliveryAddress?: string; notes?: string; fixedAssetId?: string; projectCode?: string; serviceCompletionDate?: string; prepaymentRequired?: boolean; justification?: string }
    // Vendor is required on Submit — the field lives in local state (not RHF), so
    // guard it here (drafts stay lenient, matching handleDraftSave).
    if (!selectedVendor) {
      setVendorError('Please select a vendor')
      return
    }
    // Validate line items
    const errs = validateLineItems(lineItems)
    if (Object.keys(errs).length > 0) {
      setLineErrors(errs)
      return
    }
    if (estimatedAmount === 0) {
      setLineErrors({ '0': { unitPrice: NO_PRICE_AT_ALL } })
      return
    }
    // Hard-block guard — Submit button is already disabled, but guard the
    // programmatic path in case it's invoked some other way.
    if (isHardBlock) return
    // Department is required at submit time: the approval engine raises when it
    // can't resolve a dept_manager for a NULL department. Default is pre-filled
    // from the user's own department, so this only bites when cleared/unset.
    if (!selectedDepartmentId) {
      setDepartmentError('Department is required')
      return
    }
    // Budget account is required for every type except Type 1. Without it the
    // server's budget check short-circuits, so an unbudgeted PR would sail past
    // even a `hard_block` config. epms-api rejects this with a 409 — catch it
    // here so the user gets a field-level message instead.
    const budgetErr = budgetAccountError(selectedType, selectedCostCenterId, selectedL2)
    if (budgetErr) {
      setBudgetError(budgetErr)
      return
    }
    // Factor combo: when the selected Account has decomposition factors, every
    // factor must have a value picked (matches the per-PR Required policy).
    if (accountFactors.length > 0) {
      const missing = accountFactors.filter((f) => !factorCombo[f.factor_code])
      if (missing.length > 0) {
        setFactorComboError(
          `Select a value for: ${missing.map((f) => f.factor_name).join(', ')}`,
        )
        return
      }
    }
    // Over-budget but pre-approval allowed: require non-empty justification.
    const justification = (formData.justification ?? '').trim()
    if (isOverBudget && !isHardBlock && !justification) {
      setError('justification', { type: 'manual', message: 'Justification is required for over-budget PRs' })
      return
    }
    setIsSubmitting(true)
    setSubmitError(null)
    let newPr: { id: string } | null = null
    try {
      newPr = await createPr.mutateAsync({
        title: formData.title,
        type: selectedType!,
        currency,
        vendor_id: selectedVendor?.id,
        is_prepaid: formData.prepaymentRequired ?? false,
        project_code: formData.projectCode || undefined,
        fixed_asset_id: formData.fixedAssetId || undefined,
        cost_center_id: selectedCostCenterId,
        department_id: selectedDepartmentId,
        budget_code: selectedL2 || undefined,
        factor_combo: accountFactors.length > 0 ? factorCombo : undefined,
        required_by: formData.requiredBy,
        service_completion_date: formData.serviceCompletionDate || undefined,
        // Only sent for the service/project pair — on a physical PR the picker
        // is not rendered, and storing an owner there would be a deviation
        // that isn't one. For 4/6 it is ALWAYS sent, including when it is the
        // requester themselves: the field is a populated combo box, so what it
        // shows is what gets saved. `?? user?.id` is belt-and-braces for a
        // render where the default effect has not run yet.
        owner_id: isServiceType(selectedType)
          ? (selectedOwner?.id ?? user?.id)
          : undefined,
        delivery_address: formData.deliveryAddress || config?.delivery_address || undefined,
        notes: formData.notes,
        over_budget_justification: isOverBudget ? justification : undefined,
        // amount / vendor_name / line_total are recomputed server-side.
        line_items: lineItems.map((item) => ({
          description: item.description,
          material_id: item.materialId || undefined,
          supplier_item_id: item.supplierItemId || undefined,
          qty: item.qty,
          unit: item.unit,
          unit_price: item.unitPrice,
          notes: item.notes || undefined,
        })),
      })
      const created = newPr
      await Promise.all(attachments.map((f) => prAttachmentService.upload(created.id, f)))
      await prService.action(created.id, { action: 'submit' })
      replaceTab(`/pr/${created.id}`)
    } catch (err) {
      // The refusal used to vanish: nothing on the page, and each further
      // click saved another draft (PR-20261028-0005…0009, ISS-0166). Once the
      // PR exists it is a draft — go to it, with the reason, and submit from
      // there. Before that, the form stays and says why.
      const message = errorText(err, 'The purchase request could not be submitted', (e) => e instanceof Error)
      if (newPr) {
        rememberSubmitFailure(newPr.id, `Saved as a draft but not submitted: ${message}`)
        replaceTab(`/pr/${newPr.id}/edit`)
      } else {
        setSubmitError(message)
      }
    } finally {
      setIsSubmitting(false)
    }
  }

  const handleDraftSave = async () => {
    const values = getValues()
    if (!values.title?.trim() || !selectedType) return
    const draftErrs = draftLineErrors(lineItems)
    if (Object.keys(draftErrs).length > 0) { setLineErrors(draftErrs); return }
    setSubmitError(null)
    setIsSubmitting(true)
    let newPr: { id: string } | null = null
    try {
      const draftJustification = (values.justification ?? '').trim()
      newPr = await createPr.mutateAsync({
        title: values.title.trim(),
        type: selectedType,
        currency,
        vendor_id: selectedVendor?.id,
        cost_center_id: selectedCostCenterId,
        department_id: selectedDepartmentId,
        budget_code: selectedL2 || undefined,
        is_prepaid: values.prepaymentRequired ?? false,
        project_code: values.projectCode || undefined,
        fixed_asset_id: values.fixedAssetId || undefined,
        // Drafts may have a partial combo; only send when all factors are picked
        // to satisfy the server-side shape check (drop empty values otherwise).
        factor_combo:
          accountFactors.length > 0 &&
          accountFactors.every((f) => factorCombo[f.factor_code])
            ? factorCombo
            : undefined,
        required_by: values.requiredBy || undefined,
        service_completion_date: values.serviceCompletionDate || undefined,
        owner_id: isServiceType(selectedType)
          ? (selectedOwner?.id ?? user?.id)
          : undefined,
        delivery_address: values.deliveryAddress || config?.delivery_address || undefined,
        notes: values.notes,
        over_budget_justification: draftJustification || undefined,
        // amount / vendor_name / line_total are recomputed server-side.
        line_items: lineItems
          .filter((item) => item.description.trim())
          .map((item) => ({
            description: item.description,
            material_id: item.materialId || undefined,
            supplier_item_id: item.supplierItemId || undefined,
            qty: item.qty,
            unit: item.unit,
            unit_price: item.unitPrice,
            notes: item.notes || undefined,
          })),
      })
      const created = newPr
      await Promise.all(attachments.map((f) => prAttachmentService.upload(created.id, f)))
      replaceTab(`/pr/${created.id}`)
    } catch (err) {
      // A refused file used to leave the form open, silent, and each further
      // click saved another draft (ISS-0410). The draft exists: open it, with
      // the reason at the top; before that, the form says why.
      const message = errorText(err, 'The draft could not be saved', (e) => e instanceof Error)
      if (newPr) {
        rememberSubmitFailure(newPr.id, `Saved as a draft, but not every attachment was saved: ${message}`)
        replaceTab(`/pr/${newPr.id}/edit`)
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

  // Applied once. Left set, it re-selected the copied vendor every time the
  // field was emptied — Backspace and × could never clear it (ISS-0151). The
  // user editing the field ends it too, even before the vendor was found.
  useEffect(() => {
    if (!copyVendorId || selectedVendor) return
    const match = vendorsData?.items.find((v) => v.id === copyVendorId)
    if (match) {
      setSelectedVendor(match)
      setVendorQuery('')
      setCopyVendorId(null)
    }
  }, [copyVendorId, vendorsData, selectedVendor])

  // The copied vendor is not among the active vendors of that name: it was
  // deactivated. Empty the field and say so (ISS-0400).
  useEffect(() => {
    if (!copyVendorId || selectedVendor || !sourcePr || vendorsFetching || !vendorsData) return
    if (vendorQuery !== (sourcePr.vendor_name ?? '')) return
    if (vendorsData.items.some((v) => v.id === copyVendorId)) return
    setCopyVendorId(null)
    setVendorQuery('')
    setCopyVendorNote(
      `The vendor of ${sourcePr.number}${sourcePr.vendor_name ? ` (${sourcePr.vendor_name})` : ''} is no longer active — choose a vendor.`,
    )
  }, [copyVendorId, selectedVendor, sourcePr, vendorsFetching, vendorsData, vendorQuery])

  useEffect(() => {
    if (selectedType) setValue('procurementType', selectedType)
  }, [selectedType, setValue])

  // Owner defaults to the signed-in requester — a DEFAULT, set once, not an
  // invariant: the guard is `selectedOwner` being unset, so a requester who
  // picks someone else keeps that choice even as this effect re-runs.
  useEffect(() => {
    if (selectedOwner || !user?.id) return
    setSelectedOwner({
      id: user.id,
      full_name: user.name,
      email: user.email,
      role: user.role,
      department_id: user.department_id ?? null,
      department_name: user.department ?? null,
    })
  }, [user, selectedOwner])

  const requiresBudget = requiresBudgetAccount(selectedType)
  const requiresFixedAsset = selectedType === 5
  const requiresProject = selectedType === 6
  // Type 6 (Project-Related) follows the same service GR flow as type 4 —
  // api/v1/gr.py has always treated the pair identically. Asking only type 4
  // for a date left every project PO permanently outside the reminder sweep.
  const requiresServiceDate = isServiceType(selectedType)

  return (
    <div className="flex flex-col gap-6">
      {/* Page header */}
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-3">
          <Link to="/pr">
            <IconButton label="Back" variant="ghost" size="icon-sm" icon={<ArrowLeft className="h-4 w-4" />} />
          </Link>
          <PageTitle>
            {sourcePr ? `New Purchase Requisition — Copy of ${sourcePr.number}` : 'New Purchase Requisition'}
          </PageTitle>
        </div>
        {sourcePr && (
          <div className="rounded-lg border border-info-line bg-info-soft px-4 py-2.5 text-sm text-info-fg">
            Copied from <span className="font-medium">{sourcePr.number}</span> — review all fields before submitting. Required By date has been cleared.
          </div>
        )}
      </div>

      <form onSubmit={handleSubmit(onSubmit as Parameters<typeof handleSubmit>[0])} noValidate>
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          {/* Main form */}
          <div className="lg:col-span-9 flex flex-col gap-6">

            {/* Procurement Type */}
            <div className="rounded-xl bg-surface shadow-sm p-6">
              <h2 className="text-base font-semibold text-fg mb-4">
                Select Procurement Type <span className="text-danger-fg">*</span>
              </h2>
              <ProcurementTypeSelector value={selectedType} onChange={setSelectedType} />
              {errors.procurementType && (
                <p className="mt-2 text-xs text-danger-fg">{errors.procurementType.message}</p>
              )}
            </div>

            {/* Basic info */}
            {selectedType && (
                <div className="rounded-xl bg-surface shadow-sm p-6 flex flex-col gap-5">
                  <h2 className="text-base font-semibold text-fg">Requisition Details</h2>

                  {/* PR Title */}
                  <FormField label="PR Title / Description" required htmlFor="title" error={errors.title?.message}>
                    <Input
                      id="title"
                      placeholder="Brief description of what you need"
                      error={!!errors.title}
                      {...register('title')}
                    />
                  </FormField>

                  {/* Vendor search */}
                  <div className="flex flex-col gap-1.5">
                    <label className="text-sm font-medium text-fg-secondary">
                      Preferred Vendor <span className="text-danger-fg">*</span>
                    </label>
                    <div className="relative">
                      <div className="relative" ref={vendorAnchorRef}>
                        <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-muted" />
                        <Input
                          type="text"
                          placeholder="Search vendor by name or POID…"
                          value={selectedVendor ? selectedVendor.name : vendorQuery}
                          onFocus={() => { setVendorOpen(true); if (selectedVendor) setVendorQuery('') }}
                          onChange={(e) => { setVendorQuery(e.target.value); setSelectedVendor(null); setCopyVendorId(null); setCopyVendorNote(null); setVendorOpen(true) }}
                          onKeyDown={vendorKeys.onKeyDown}
                          onClick={vendorKeys.onClick}
                          error={!!(vendorError && !selectedVendor)}
                          className="pl-9 pr-3"
                        />
                        {selectedVendor && (
                          <IconButton variant="subtle" size="icon-xs" label="Clear"
                            type="button"
                            onClick={() => { setSelectedVendor(null); setVendorQuery(''); setCopyVendorId(null) }}
                            className="absolute right-1.5 top-1/2 -translate-y-1/2"
                            icon={<X className="h-3.5 w-3.5" />}
                          />
                        )}
                      </div>
                      {vendorOpen && !selectedVendor && vendorRect && (
                        <>
                          <DropdownPortal panelRef={vendorKeys.listRef} anchorRect={vendorRect} onClose={() => setVendorOpen(false)}>
                            {filteredVendors.map((v, i) => (
                              <MenuItem
                                key={v.id}
                                active={i === vendorKeys.active}
                                type="button"
                                onClick={() => { setSelectedVendor(v); setVendorOpen(false); setVendorQuery(''); setVendorError(null) }}
                              >
                                <Badge className="font-mono">{v.code}</Badge>
                                {v.name}
                              </MenuItem>
                            ))}
                            {filteredVendors.length === 0 && (
                              <p className="px-3 py-2 text-sm text-fg-muted">No vendors found</p>
                            )}
                            {/* "+ Add new vendor" removed: it had no action at all (ISS-0242). */}
                          </DropdownPortal>
                        </>
                      )}
                    </div>
                    {selectedVendor && (
                      <p className="text-xs text-success-fg"><Check aria-hidden className="mr-1 inline h-3 w-3 -mt-0.5" />{selectedVendor.name} ({selectedVendor.code})</p>
                    )}
                    {copyVendorNote && !selectedVendor && !vendorError && (
                      <p className="text-xs text-warning-fg">{copyVendorNote}</p>
                    )}
                    {vendorError && !selectedVendor && (
                      <p className="text-xs text-danger-fg">{vendorError}</p>
                    )}
                  </div>

                  {/* Department — drives cost center / budget filtering and approval routing */}
                  <div className="flex flex-col gap-1.5">
                    <label className="text-sm font-medium text-fg-secondary">
                      Department <span className="text-danger-fg">*</span>
                    </label>
                    <Select
                      value={selectedDepartmentId ?? ''}
                      onChange={(e) => {
                        setSelectedDepartmentId(e.target.value || undefined)
                        setDepartmentError(null)
                        setCopyDeptNote(null)
                        // department changed → clear cost-center cascade (cc belongs to the old dept)
                        setSelectedCostCenter(''); setSelectedCostCenterId(undefined)
                        setSelectedL1(''); setSelectedL1Obj(null); setSelectedL2('')
                        setFactorCombo({}); setFactorComboError(null)
                      }}
                    >
                      <option value="">Select Department…</option>
                      {departments.map((d) => (
                        <option key={d.id} value={d.id}>{d.name}</option>
                      ))}
                    </Select>
                    {departmentError && (
                      <p className="text-xs text-danger-fg">{departmentError}</p>
                    )}
                    {copyDeptNote && !departmentError && (
                      <p className="text-xs text-warning-fg">{copyDeptNote}</p>
                    )}
                  </div>

                  {/* Budget — hidden for Type 1 */}
                  {requiresBudget && (
                    <div className="flex flex-col gap-2">
                      <label className="text-sm font-medium text-fg-secondary">
                        Budget Account <span className="text-danger-fg">*</span>
                      </label>
                      {/* Step 1: Cost Center */}
                      <Select
                        value={selectedCostCenter}
                        onChange={(e) => {
                          const code = e.target.value
                          setSelectedCostCenter(code)
                          setSelectedCostCenterId(costCenters.find((cc) => cc.code === code)?.id)
                          setSelectedL1(''); setSelectedL1Obj(null); setSelectedL2('')
                        }}
                      >
                        <option value="">Select Cost Center…</option>
                        {costCenters.map((cc) => (
                          <option key={cc.id} value={cc.code}>{cc.name}</option>
                        ))}
                      </Select>
                      {/* Step 2: L1 Category (scoped to cost center) */}
                      <Select
                        value={selectedL1}
                        onChange={(e) => {
                          const code = e.target.value
                          setSelectedL1(code)
                          setSelectedL1Obj(ccL1Groups.find((l) => l.code === code) ?? null)
                          setSelectedL2('')
                        }}
                        disabled={!selectedCostCenter}
                      >
                        <option value="">Select L1 Category…</option>
                        {ccL1Groups.map((l1) => (
                          <option key={l1.id} value={l1.code}>{l1.name}</option>
                        ))}
                      </Select>
                      {/* Step 3: L2 Account */}
                      <Select
                        value={selectedL2}
                        onChange={(e) => { setSelectedL2(e.target.value); setBudgetError(null) }}
                        disabled={!selectedL1}
                      >
                        <option value="">Select L2 Sub-account…</option>
                        {ccL2Accounts.map((l2) => (
                          <option key={l2.id} value={l2.code}>{l2.code} — {l2.name}</option>
                        ))}
                      </Select>
                      {budgetError && (
                        <p className="text-xs text-danger-fg">{budgetError}</p>
                      )}
                    </div>
                  )}

                  {/* Factor selectors — shown when the chosen Budget Account has factors configured */}
                  {accountFactors.length > 0 && (
                    <div className="rounded-lg border border-primary-200 bg-primary-50/40 p-3">
                      <div className="mb-2 flex items-baseline justify-between gap-2">
                        <p className="text-xs font-semibold text-primary-800">
                          Decomposition Factors — required
                        </p>
                        <p className="text-2xs text-primary-700/80">
                          Pick a value for each factor so this PR's budget impact maps to the right breakdown line.
                        </p>
                      </div>
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                        {accountFactors.map((f) => {
                          const activeValues = f.values.filter((v) => v.is_active)
                          const current = factorCombo[f.factor_code] ?? ''
                          return (
                            <div key={f.id} className="flex flex-col gap-1">
                              <label className="text-2xs font-medium text-fg-secondary">
                                {f.factor_name}
                                <span className="ml-1 font-mono text-fg-muted">({f.factor_code})</span>
                              </label>
                              <Select selectSize="sm"
                                value={current}
                                onChange={(e) => {
                                  const v = e.target.value
                                  setFactorCombo((prev) => {
                                    const next = { ...prev }
                                    if (v) next[f.factor_code] = v
                                    else delete next[f.factor_code]
                                    return next
                                  })
                                  setFactorComboError(null)
                                }}
                              >
                                <option value="">Select…</option>
                                {activeValues.map((v) => (
                                  <option key={v.id} value={v.value_code}>
                                    {v.value_code} — {v.value_name}
                                  </option>
                                ))}
                              </Select>
                            </div>
                          )
                        })}
                      </div>
                      {factorComboError && (
                        <p className="mt-2 text-xs text-danger-fg">{factorComboError}</p>
                      )}
                    </div>
                  )}

                  {/* Over-budget warning */}
                  {isOverBudget && selectedBudgetAccount && (
                    <OverBudgetWarning
                      accountCode={selectedL2}
                      thisAmount={estimatedAmount}
                      available={available}
                      annualBudget={annualBudget}
                    />
                  )}

                  {/* Hard-block notice — replaces justification when Budget Config = hard_block */}
                  {isHardBlock && (
                    <div className="rounded-md border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
                      <p className="font-medium">Submission blocked — over budget</p>
                      <p className="mt-1 text-danger-fg">
                        Budget Config is set to <strong>Hard block</strong>. This PR cannot be submitted while it exceeds the available budget for account {selectedL2}. Reduce the budget code's commitment or split the PR into smaller items.
                      </p>
                    </div>
                  )}

                  {/* Justification — required when over-budget AND mode is not hard_block (fm_gm_opm / fm_only / allow) */}
                  {isOverBudget && !isHardBlock && (
                    <FormField label="Over-Budget Justification" required htmlFor="justification" error={errors.justification?.message}>
                      <Textarea
                        id="justification"
                        {...register('justification')}
                        placeholder="Explain why this expenditure is necessary despite exceeding budget…"
                        className="min-h-20 w-full"
                      />
                    </FormField>
                  )}

                  {requiresFixedAsset && (
                    <FormField label="Fixed Asset ID" required htmlFor="fixedAssetId" error={errors.fixedAssetId?.message}>
                      <Input id="fixedAssetId" placeholder="e.g., FA-2026-0001" {...register('fixedAssetId')} />
                    </FormField>
                  )}

                  {requiresProject && (
                    <FormField label="Project Code" required htmlFor="projectCode" error={errors.projectCode?.message}>
                      <Input id="projectCode" placeholder="Search project…" {...register('projectCode')} />
                    </FormField>
                  )}

                  {requiresServiceDate && (
                    <FormField label="Service/Project Expected Completion Date" required htmlFor="serviceDate" error={errors.serviceCompletionDate?.message}>
                      {/* The browser's own date control has its icon (ISS-0400). */}
                      <Input id="serviceDate" type="date" {...register('serviceCompletionDate')} />
                    </FormField>
                  )}

                  {/* Service/Project Owner — Types 4 and 6. Defaults to the
                      requester and can be changed. Whoever is named here gets
                      the "confirm the service was delivered" task and email
                      once the completion date above passes, instead of the
                      requester (epms-api app/tasks/service_gr_due.py). */}
                  {requiresServiceDate && (
                    <div ref={ownerAnchorRef} className="flex flex-col gap-1.5">
                      <label className="text-sm font-medium text-fg-secondary" htmlFor="serviceOwner">
                        Service/Project Owner <span className="text-danger-fg">*</span>
                      </label>
                      <div className="relative">
                        <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-fg-muted" />
                        <Input
                          id="serviceOwner"
                          type="text"
                          placeholder="Search people by name…"
                          value={ownerOpen ? ownerQuery : (selectedOwner?.full_name ?? '')}
                          onFocus={() => { setOwnerOpen(true); setOwnerQuery('') }}
                          onChange={(e) => { setOwnerQuery(e.target.value); setOwnerOpen(true) }}
                          onKeyDown={ownerKeys.onKeyDown}
                          onClick={ownerKeys.onClick}
                          className="w-full pl-9 pr-3"
                        />
                      </div>
                      {ownerOpen && ownerRect && (
                        <DropdownPortal panelRef={ownerKeys.listRef} anchorRect={ownerRect} onClose={() => { setOwnerOpen(false); setOwnerQuery('') }}>
                          {owners.map((u, i) => (
                            <MenuItem
                              key={u.id}
                              active={i === ownerKeys.active}
                              type="button"
                              className="justify-between"
                              onClick={() => { setSelectedOwner(u); setOwnerOpen(false); setOwnerQuery('') }}
                            >
                              <span>{u.full_name}</span>
                              {u.department_name && <span className="text-xs text-fg-muted">{u.department_name}</span>}
                            </MenuItem>
                          ))}
                          {owners.length === 0 && (
                            <p className="px-3 py-2 text-sm text-fg-muted">No people found</p>
                          )}
                        </DropdownPortal>
                      )}
                      <p className="text-xs text-fg-muted">
                        Receives the task and email to confirm the service was delivered.
                        Defaults to you; search to hand it to someone else.
                      </p>
                    </div>
                  )}

                  <div className="flex items-center gap-2">
                    <Checkbox
                      id="prepayment"
                     
                      {...register('prepaymentRequired')}
                    />
                    <label htmlFor="prepayment" className="text-sm text-fg-secondary">Prepayment Required</label>
                  </div>

                  {/* Currency */}
                  <FormField label="Currency" required htmlFor="currency">
                    <Select
                      id="currency"
                      value={currency}
                      onChange={(e) => setCurrency(e.target.value as Currency)}
                      className="w-full"
                    >
                      {enabledCurrencyOptions(config, currency).map((c) => (
                        <option key={c.value} value={c.value}>{c.value} — {c.label}</option>
                      ))}
                    </Select>
                  </FormField>

                  {/* Delivery address — optional */}
                  <FormField
                    label="Delivery Address / Location"
                    htmlFor="delivery"
                    error={errors.deliveryAddress?.message}
                    // Not value, placeholder and hint all the same address
                    // (ISS-0452 D): the placeholder is an example, the hint
                    // says what a blank field means.
                    hint={(watch('deliveryAddress') ?? '').trim() ? undefined
                      : config?.delivery_address ? `Left blank: the company address (${config.delivery_address}) is used.`
                        : 'Left blank: the company address is used once it is set in Company Settings.'}
                  >
                    <Input
                      id="delivery"
                      placeholder="e.g. Loading dock B, Technical Warehouse"
                      {...register('deliveryAddress')}
                    />
                  </FormField>

                  <FormField label="Required By Date" required htmlFor="requiredBy" error={errors.requiredBy?.message}>
                    <Input id="requiredBy" type="date" error={!!errors.requiredBy} {...register('requiredBy')} />
                  </FormField>
                </div>
            )}

            {/* Action bar fallback when no type selected yet */}
            {!selectedType && (
              <Card inset className="flex items-center justify-between px-6 py-4">
                <Link to="/pr">
                  <Button type="button" variant="secondary">Cancel</Button>
                </Link>
                <Button data-assistant-clear type="submit" disabled
                  disabledReason="Pick a procurement type above first." reasonPlacement="beside">Submit for Approval</Button>
              </Card>
            )}
          </div>

          {selectedType && (
              <>
                {/* Line Items — separate card, across the full page width
                    (under the sidebar too) so its columns are not squeezed and
                    the placeholders are not cut (ISS-0306). */}
                <div className="lg:col-span-12 rounded-xl bg-surface shadow-sm p-6">
                  <PrLineItems
                    procurementType={selectedType}
                    items={lineItems}
                    onChange={(items) => { setLineItems(items); setLineErrors({}) }}
                    errors={lineErrors}
                    currency={currency}
                  />
                  {lineErrorsSummary(lineErrors) && (
                    <p className="mt-2 text-xs text-danger-fg">{lineErrorsSummary(lineErrors)}</p>
                  )}
                </div>

                <div className="lg:col-span-9 flex flex-col gap-6">
                {/* Supporting documents + notes */}
                <div className="rounded-xl bg-surface shadow-sm p-6 flex flex-col gap-5">
                  <h2 className="text-base font-semibold text-fg">Supporting Documents &amp; Notes</h2>

                  <div className="flex flex-col gap-2">
                    <label className="text-sm font-medium text-fg-secondary">Attachments</label>
                    <label
                      htmlFor="file-upload"
                      className="flex cursor-pointer flex-col items-center gap-2 rounded-lg border-2 border-dashed border-line-strong p-6 text-center hover:border-primary-400 hover:bg-primary-50 transition-colors"
                    >
                      <Upload className="h-8 w-8 text-fg-muted" />
                      <div>
                        <p className="text-sm font-medium text-fg-secondary">Drag &amp; drop or click to upload</p>
                        <p className="text-xs text-fg-muted mt-1">{ATTACHMENT_RULE.hint}</p>
                      </div>
                      <FileInput id="file-upload" multiple accept={ATTACHMENT_RULE.accept} className="sr-only" onChange={handleFileInput} />
                    </label>
                    {attachmentError && <p role="alert" className="text-xs text-danger-fg">{attachmentError}</p>}
                    {attachments.map((f, i) => (
                      <div key={i} className="flex items-center gap-2 rounded-md border border-line bg-surface-subtle px-3 py-2 text-sm">
                        <Paperclip aria-hidden className="h-3.5 w-3.5 shrink-0 text-fg-muted" /><span className="flex-1 truncate text-fg-secondary">{f.name}</span>
                        <span className="text-fg-muted text-xs">{formatBytes(f.size)}</span>
                        <IconButton variant="danger-ghost" size="icon-xs"
                          type="button"
                          onClick={() => setAttachments((prev) => prev.filter((_, j) => j !== i))}
                          label="Remove file"
                          icon={<X className="h-3.5 w-3.5" />}
                        />
                      </div>
                    ))}
                  </div>

                  <FormField label="Requester Notes" htmlFor="notes">
                    <Textarea
                      id="notes"
                      {...register('notes')}
                      placeholder="Any additional context for the approver…"
                      className="min-h-20 w-full"
                    />
                  </FormField>
                </div>

                {/* Action bar — inside 8-col column so it aligns with cards above */}
                <Card inset className="flex items-center justify-between px-6 py-4">
                  <Link to="/pr">
                    <Button type="button" variant="secondary">Cancel</Button>
                  </Link>
                  {submitError && (
                    <p role="alert" className="flex-1 mx-4 text-sm text-danger-fg">{submitError}</p>
                  )}
                  <div data-assistant-clear className="flex items-center gap-3">
                    <Button type="button" variant="secondary" disabled={isSubmitting} onClick={handleDraftSave}>Save as Draft</Button>
                    <Button type="submit" disabled={!selectedType || isSubmitting || isHardBlock}
                      disabledReason={isHardBlock ? 'Over budget: this account blocks submission.' : undefined}>
                      {isSubmitting ? 'Submitting…' : 'Submit for Approval'}
                    </Button>
                  </div>
                </Card>
                </div>
              </>
          )}

          {/* Sidebar — placed in the first row beside the main column, so the
              full-width Line Items card can run under it. */}
          <div className="lg:col-span-3 lg:col-start-10 lg:row-start-1 flex flex-col gap-4">
            {/* Budget balance widget */}
            {selectedL2 && selectedBudgetAccount && (
              <BudgetBalanceWidget
                data={{
                  accountCode: selectedL2,
                  accountName: selectedBudgetAccount.name,
                  annualBudget: annualBudget,
                  committed: committed,
                  actualSpent: actualSpent,
                }}
                thisAmount={estimatedAmount}
              />
            )}

            {/* Tips card */}
            <div className="rounded-xl bg-surface shadow-sm p-4">
              <h3 className="text-sm font-semibold text-fg-secondary mb-3">Tips</h3>
              <ul className="space-y-2 text-xs text-fg-muted">
                <li>• Select the procurement type that best matches your purchase</li>
                <li>• Type 1 (Raw Materials) does not require a budget code</li>
                <li>• Add all items in the Line Items table — totals update automatically</li>
                <li>• Types 1 &amp; 3 include a Material ID field per line item</li>
                <li>• If over-budget, provide a detailed justification</li>
                <li>• Attach vendor quotes to speed up approval</li>
              </ul>
            </div>
          </div>
        </div>
      </form>
    </div>
  )
}
