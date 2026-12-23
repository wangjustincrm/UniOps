import { useEffect, useRef, useState, type ChangeEvent } from 'react'
import { Plus, Trash2, AlertTriangle, CheckCircle2, ArrowLeft } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { addDaysISO, cn, formatAmount, formatBytes, todayISO } from '@/lib/utils'
import { invoiceDateWarnings } from '@/lib/invoiceDateCheck'
import { useCreateFreightInvoice, useUploadFreightAttachment } from '@/hooks/useFreight'
import {
  freightService, readFreightInvoice,
  type ChargeType, type FreightCarrier, type FreightOcrResult,
} from '@/services/freight'
import { CHARGE_TYPE_LABEL, cents, isDateOnly, num } from '@/pages/freight/freightUi'
import { IconButton, useNoticeDialog, Spinner, errorText } from '@uniops/shell'

import { Modal, Select, TBody, TFoot, THead, Table, Td, Textarea, Th, Tr, Card } from '@uniops/shell'
interface LineDraft {
  key: number
  charge_type: ChargeType
  tracking_no: string
  packages: string        // comma-separated package numbers
  reference: string
  ship_date: string       // YYYY-MM-DD or ''
  description: string
  amount: string
  tax_amount: string
}

let nextKey = 1
const emptyLine = (): LineDraft => ({
  key: nextKey++, charge_type: 'shipment', tracking_no: '', packages: '', reference: '',
  ship_date: '', description: '', amount: '', tax_amount: '0',
})

const splitPackages = (s: string) => s.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean)

type Step = 'reading' | 'review'

/**
 * The courier half of Invoices → Upload Invoice. The upload form hands over
 * once the invoice's vendor turns out to be a carrier's (Freight → Carriers):
 * a carrier's invoice is always a courier invoice. The same PDF is read again
 * for its per-shipment detail, and the reviewer checks the lines here.
 */
export function CourierInvoiceReview({ carrier, file, queueLabel, onBack, onClose, onCreated, embedded = false }: {
  carrier: FreightCarrier
  /** Render inside the Upload Invoice window (right of its PDF preview) instead
   *  of a dialog of its own: narrow column, lines as cards, own Save bar. */
  embedded?: boolean
  /** The PDF the upload form was given; null = entered by hand. */
  file: File | null
  /** "Invoice 2 of 5" when stepping through a split PDF. */
  queueLabel?: string
  /** Back to the upload form to pick another vendor (not a courier invoice after all). */
  onBack: () => void
  onClose: () => void
  onCreated: (id: string) => void
}) {
  const carrierId = carrier.id
  // "Saved, but the PDF did not attach" — was a browser alert; still waits for OK.
  const notice = useNoticeDialog()
  const [step, setStep] = useState<Step>(file ? 'reading' : 'review')
  const [ocrError, setOcrError] = useState<{ msg: string; kind: 'file' | 'service' } | null>(null)
  const [ocr, setOcr] = useState<FreightOcrResult | null>(null)

  // Review form
  const [invoiceNo, setInvoiceNo] = useState('')
  const [invoiceDate, setInvoiceDate] = useState('')
  const [dueDate, setDueDate] = useState('')
  const [dueTouched, setDueTouched] = useState(false)
  // ISS-0260: the read date is checked until the user sets it themselves.
  const [invDateFromAi, setInvDateFromAi] = useState(false)
  const [currency, setCurrency] = useState('CAD')
  const [amount, setAmount] = useState('')
  const [tax, setTax] = useState('0')
  const [notes, setNotes] = useState('')
  const [lines, setLines] = useState<LineDraft[]>([emptyLine()])
  const [saveError, setSaveError] = useState<string | null>(null)

  const createInvoice = useCreateFreightInvoice()
  const uploadAttachment = useUploadFreightAttachment()
  const saving = createInvoice.isPending || uploadAttachment.isPending

  // ── Duplicate check (carrier + invoice number) ────────────────────────────
  const [dup, setDup] = useState<{ checking: boolean; duplicate: boolean; detail: string | null }>({
    checking: false, duplicate: false, detail: null,
  })
  useEffect(() => {
    const n = invoiceNo.trim()
    if (step !== 'review' || !carrierId || !n) {
      setDup({ checking: false, duplicate: false, detail: null })
      return
    }
    let live = true
    setDup((d) => ({ ...d, checking: true }))
    const t = setTimeout(() => {
      freightService.duplicateCheck(carrierId, n)
        .then((r) => { if (live) setDup({ checking: false, duplicate: r.duplicate, detail: r.detail }) })
        .catch(() => { if (live) setDup({ checking: false, duplicate: false, detail: null }) })
    }, 400)
    return () => { live = false; clearTimeout(t) }
  }, [carrierId, invoiceNo, step])

  // ── Read the PDF ──────────────────────────────────────────────────────────
  const fillFrom = (r: FreightOcrResult) => {
    setInvoiceNo(r.invoice_number ?? '')
    const inv = isDateOnly(r.invoice_date) ? r.invoice_date : ''
    setInvoiceDate(inv)
    setInvDateFromAi(Boolean(inv))
    setDueDate(isDateOnly(r.due_date) ? r.due_date : (inv ? addDaysISO(inv, 30) : ''))
    setDueTouched(isDateOnly(r.due_date))
    setCurrency(r.currency || 'CAD')
    setAmount(r.amount ?? '')
    setTax(r.tax_amount ?? '0')
    setLines(r.lines.length > 0
      ? r.lines.map((l) => ({
          key: nextKey++,
          charge_type: l.charge_type,
          tracking_no: l.tracking_no ?? '',
          // The lead number is stored with the packages server-side anyway;
          // listing only the children here keeps the field readable.
          packages: l.package_tracking_nos.filter((p) => p !== l.tracking_no).join(', '),
          reference: l.reference ?? '',
          ship_date: isDateOnly(l.ship_date) ? l.ship_date : '',
          description: l.description ?? '',
          amount: l.amount,
          tax_amount: l.tax_amount,
        }))
      : [emptyLine()])
  }

  // Read once, on arrival. `readStarted` keeps React's dev double-mount from
  // paying for a second model call; `mounted` (not a per-run flag) decides
  // whether the answer still has somewhere to go — a per-run flag would be
  // cleared by that double-mount and the only read's answer thrown away,
  // leaving the form "reading" for ever.
  const readStarted = useRef(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])
  useEffect(() => {
    if (!file || readStarted.current) return
    readStarted.current = true
    readFreightInvoice(file).then((res) => {
      if (!mounted.current) return
      if (!res.ok) {
        setOcrError({
          kind: res.kind,
          msg: res.kind === 'service'
            ? 'The AI reading service is unavailable right now. This is not a problem with your file — enter the shipment lines by hand, and let IT know.'
            : `The shipment detail could not be read: ${res.error}. Enter the lines by hand.`,
        })
      } else {
        setOcr(res.data)
        fillFrom(res.data)
      }
      setStep('review')
    })
  }, [file]) // eslint-disable-line react-hooks/exhaustive-deps

  const changeInvoiceDate = (v: string) => {
    setInvoiceDate(v)
    setInvDateFromAi(false)
    if (!dueTouched && isDateOnly(v)) setDueDate(addDaysISO(v, 30))
  }

  const updateLine = (key: number, patch: Partial<LineDraft>) =>
    setLines((ls) => ls.map((l) => (l.key === key ? { ...l, ...patch } : l)))

  // ── Live checks ───────────────────────────────────────────────────────────
  const linesAmount = cents(lines.reduce((s, l) => s + num(l.amount), 0))
  const linesTax = cents(lines.reduce((s, l) => s + num(l.tax_amount), 0))
  const headerAmount = cents(num(amount))
  const headerTax = cents(num(tax))
  const amountOk = amount.trim() !== '' && linesAmount === headerAmount
  const taxOk = linesTax === headerTax
  const ocrCarrierMismatch = !!ocr?.carrier && ocr.carrier !== 'OTHER' && !!carrier &&
    carrier.code.toUpperCase() !== ocr.carrier.toUpperCase()

  const save = async () => {
    if (saving) return
    setSaveError(null)
    if (!invoiceNo.trim()) return setSaveError('Enter the invoice number.')
    if (!isDateOnly(invoiceDate)) return setSaveError('Enter the invoice date.')
    if (!isDateOnly(dueDate)) return setSaveError('Enter the due date.')
    if (amount.trim() === '' || isNaN(Number(amount))) return setSaveError('Enter the amount before tax.')
    if (isNaN(Number(tax))) return setSaveError('The tax amount is not a number.')
    if (lines.length === 0) return setSaveError('Add at least one line.')
    const bad = lines.findIndex((l) => l.amount.trim() === '' || isNaN(Number(l.amount)) || isNaN(Number(l.tax_amount || 0)))
    if (bad >= 0) return setSaveError(`Line ${bad + 1} needs a valid amount.`)
    if (dup.checking) return setSaveError('Still checking for a duplicate invoice — try again in a moment.')
    if (dup.duplicate) return setSaveError(`This invoice is already recorded${dup.detail ? ` (${dup.detail})` : ''}.`)

    let created
    try {
      created = await createInvoice.mutateAsync({
        carrier_id: carrierId,
        vendor_invoice_number: invoiceNo.trim(),
        invoice_date: invoiceDate,
        due_date: dueDate,
        currency: currency.trim().toUpperCase() || 'CAD',
        amount: Number(amount),
        tax_amount: Number(tax || 0),
        file_name: file?.name ?? null,
        file_size: file ? formatBytes(file.size) : null,
        notes: notes.trim() || null,
        lines: lines.map((l) => ({
          charge_type: l.charge_type,
          tracking_no: l.tracking_no.trim() || null,
          package_tracking_nos: splitPackages(l.packages),
          reference: l.reference.trim() || null,
          ship_date: l.ship_date || null,
          description: l.description.trim() || null,
          amount: Number(l.amount),
          tax_amount: Number(l.tax_amount || 0),
        })),
      })
    } catch (e) {
      setSaveError(errorText(e, 'Could not save the invoice', (e) => e instanceof Error))
      return
    }
    if (file) {
      try {
        await uploadAttachment.mutateAsync({ invoiceId: created.id, file })
      } catch (e) {
        // The invoice exists; only the PDF is missing. Say so and carry on —
        // the invoice page can attach it again.
        await notice.show({
          title: 'PDF not attached',
          message: `The invoice was saved, but the PDF did not attach: ${errorText(e, 'Something went wrong', (e) => e instanceof Error)}. Attach it again from the invoice page.`,
        })
      }
    }
    onCreated(created.id)
  }

  // ── Render ────────────────────────────────────────────────────────────────
  if (step === 'reading' && embedded) {
    return (
      <div className="flex items-center gap-2 rounded-lg border border-primary-100 bg-primary-50 px-3 py-2.5 text-sm text-primary-700">
        <Spinner className="shrink-0 text-current" />
        {carrier.vendor_name ?? carrier.name} is a courier — reading the invoice shipment by shipment. A long bill can take up to a minute…
      </div>
    )
  }
  if (step === 'reading') {
    return (
      // A step in progress: no Escape (ISS-0345).
      <Modal open onClose={onClose} title="Courier invoice" description={`${carrier.name}${file ? ` · ${file.name}` : ''}`}
        closeOnEscape={false} size="full" className="max-w-lg">
        <div className="flex items-center gap-2 rounded-lg border border-primary-100 bg-primary-50 px-3 py-2.5 text-sm text-primary-700">
          <Spinner className="text-current" />
          {carrier.vendor_name ?? carrier.name} is a courier — reading the invoice shipment by shipment. A long bill can take up to a minute…
        </div>
      </Modal>
    )
  }

  const body = (
      <div className="flex flex-col gap-5">
        <div className="flex items-start justify-between gap-3 rounded-lg border border-primary-100 bg-primary-50 px-3 py-2.5 text-xs text-primary-800">
          <p>
            <span className="font-semibold">{carrier.vendor_name ?? carrier.name}</span> is a courier (Freight → Carriers), so this is a
            courier invoice: check one line per shipment, pickup or fee below. After saving, each line is matched to a
            registered tracking number and cost center.
          </p>
          <Button variant="link" type="button" onClick={onBack} disabled={saving}
            className="shrink-0 gap-1">
            <ArrowLeft className="h-3.5 w-3.5" /> Different vendor
          </Button>
        </div>
        {ocrError && (
          <div className={cn('rounded-lg border px-3 py-2.5 text-xs',
            ocrError.kind === 'service' ? 'border-warning-line bg-warning-soft text-warning-fg' : 'border-danger-line bg-danger-soft text-danger-fg')}>
            {ocrError.msg}
          </div>
        )}
        {(ocr?.warnings.length ?? 0) > 0 && (
          <div className="rounded-lg border border-warning-line bg-warning-soft px-3 py-2.5 text-xs text-warning-fg">
            <p className="font-semibold mb-1 flex items-center gap-1.5"><AlertTriangle className="h-3.5 w-3.5" /> Check these before saving</p>
            <ul className="list-disc pl-5 space-y-0.5">
              {ocr!.warnings.map((w, i) => <li key={i}>{w}</li>)}
            </ul>
          </div>
        )}
        {ocrCarrierMismatch && (
          <div className="rounded-lg border border-warning-line bg-warning-soft px-3 py-2 text-xs text-warning-fg">
            This reads like a {ocr!.carrier} invoice, but the vendor is {carrier.vendor_name ?? carrier.name}'s ({carrier.name}). Check the vendor.
          </div>
        )}

        {/* Header */}
        <div className={cn('grid grid-cols-2 gap-3', !embedded && 'md:grid-cols-4')}>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Carrier</label>
            <div className="flex h-10 items-center rounded-lg border border-line bg-surface-subtle px-3 text-sm font-medium text-fg">
              {carrier.name}
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Invoice number *</label>
            <Input value={invoiceNo} onChange={(e: ChangeEvent<HTMLInputElement>) => setInvoiceNo(e.target.value)}
              className="font-mono" error={dup.duplicate} />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Invoice date *</label>
            <Input type="date" value={invoiceDate} onChange={(e: ChangeEvent<HTMLInputElement>) => changeInvoiceDate(e.target.value)} />
            {invDateFromAi && invoiceDateWarnings(invoiceDate, dueDate, todayISO()).map((w) => (
              <p key={w} className="text-2xs text-warning-fg flex gap-1"><AlertTriangle className="h-3 w-3 shrink-0 mt-px" />{w}</p>
            ))}
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Due date *</label>
            <Input type="date" value={dueDate} onChange={(e: ChangeEvent<HTMLInputElement>) => { setDueDate(e.target.value); setDueTouched(true) }} />
            {!dueTouched && dueDate && <p className="text-2xs text-fg-muted">Not printed — invoice date + 30 days</p>}
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Currency</label>
            <Input value={currency} onChange={(e: ChangeEvent<HTMLInputElement>) => setCurrency(e.target.value)} maxLength={3} className="uppercase" />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Amount before tax *</label>
            <Input type="number" step="0.01" value={amount} onChange={(e: ChangeEvent<HTMLInputElement>) => setAmount(e.target.value)} className="font-mono" />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Tax</label>
            <Input type="number" step="0.01" value={tax} onChange={(e: ChangeEvent<HTMLInputElement>) => setTax(e.target.value)} className="font-mono" />
          </div>
          <div className="flex flex-col gap-1.5">
            <label className="text-xs font-medium text-fg-secondary">Total</label>
            <div className="flex h-10 items-center rounded-lg border border-line bg-surface-subtle px-3 font-mono text-sm font-semibold text-fg">
              {formatAmount(cents(headerAmount + headerTax), currency || 'CAD')}
            </div>
          </div>
        </div>
        {dup.duplicate && (
          <p className="-mt-3 text-xs font-medium text-danger-fg">
            Invoice {invoiceNo.trim()} from {carrier.name} is already recorded{dup.detail ? ` (${dup.detail})` : ''}. It cannot be saved twice.
          </p>
        )}

        {/* Checks */}
        <div className="flex flex-wrap gap-3 text-xs">
          <CheckChip ok={amountOk}
            okText={`Lines add up to the amount (${formatAmount(linesAmount, currency || 'CAD')})`}
            badText={`Lines add up to ${formatAmount(linesAmount, currency || 'CAD')} before tax; the invoice says ${formatAmount(headerAmount, currency || 'CAD')} (difference ${formatAmount(cents(headerAmount - linesAmount), currency || 'CAD')}). The invoice cannot be finalized until they agree.`} />
          <CheckChip ok={taxOk} soft
            okText={`Line taxes add up to the tax (${formatAmount(linesTax, currency || 'CAD')})`}
            badText={`Line taxes add up to ${formatAmount(linesTax, currency || 'CAD')}; the invoice says ${formatAmount(headerTax, currency || 'CAD')}. The difference is spread over the lines by amount when you save.`} />
        </div>

        {/* Lines — cards beside the preview, a table in the stand-alone dialog */}
        {embedded ? (
          <div className="flex flex-col gap-2">
            {lines.map((l, i) => (
              <Card inset className="p-3 flex flex-col gap-2" key={l.key}>
                <div className="flex items-center gap-2">
                  <span className="w-5 text-xs text-fg-muted">{i + 1}</span>
                  <Select value={l.charge_type} onChange={(e) => updateLine(l.key, { charge_type: e.target.value as ChargeType })}
                    className="w-32" selectSize="sm" narrow aria-label={`Line ${i + 1} type`}>
                    {Object.entries(CHARGE_TYPE_LABEL).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                  </Select>
                  <Input type="date" value={l.ship_date} onChange={(e) => updateLine(l.key, { ship_date: e.target.value })}
                    inputSize="sm" className="w-36" aria-label={`Line ${i + 1} date`} />
                  <div className="ml-auto flex items-center gap-1.5">
                    <Input type="number" step="0.01" value={l.amount} placeholder="Amount"
                      onChange={(e) => updateLine(l.key, { amount: e.target.value })}
                      inputSize="sm" className="w-24 text-right font-mono" aria-label={`Line ${i + 1} amount`} />
                    <Input type="number" step="0.01" value={l.tax_amount} placeholder="Tax"
                      onChange={(e) => updateLine(l.key, { tax_amount: e.target.value })}
                      inputSize="sm" className="w-20 text-right font-mono" aria-label={`Line ${i + 1} tax`} />
                    <IconButton variant="danger-ghost" size="icon-sm" type="button" onClick={() => setLines((ls) => ls.filter((x) => x.key !== l.key))}
                      disabled={lines.length === 1}
                      label="Remove line"
                      icon={<Trash2 className="h-3.5 w-3.5" />} />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2 pl-7">
                  <Input value={l.tracking_no} placeholder="Tracking no" onChange={(e) => updateLine(l.key, { tracking_no: e.target.value })}
                    inputSize="sm" className="font-mono" aria-label={`Line ${i + 1} tracking number`} />
                  <Input value={l.packages} placeholder="Other packages (comma separated)" onChange={(e) => updateLine(l.key, { packages: e.target.value })}
                    inputSize="sm" className="font-mono" aria-label={`Line ${i + 1} other packages`} />
                  <Input value={l.reference} placeholder="Reference" onChange={(e) => updateLine(l.key, { reference: e.target.value })}
                    inputSize="sm" aria-label={`Line ${i + 1} reference`} />
                  <Input value={l.description} placeholder="Description" onChange={(e) => updateLine(l.key, { description: e.target.value })}
                    inputSize="sm" aria-label={`Line ${i + 1} description`} />
                </div>
              </Card>
            ))}
            <div className="flex items-center justify-between rounded-lg bg-surface-subtle px-3 py-2 text-xs font-semibold">
              <Button variant="link" type="button" onClick={() => setLines((ls) => [...ls, emptyLine()])}
                className="gap-1">
                <Plus className="h-3.5 w-3.5" /> Add line
              </Button>
              <span className="font-mono">
                <span className={amountOk ? 'text-fg' : 'text-danger-fg'}>{formatAmount(linesAmount, currency || 'CAD')}</span>
                <span className="text-fg-muted"> · tax </span>
                <span className={taxOk ? 'text-fg' : 'text-warning-fg'}>{formatAmount(linesTax, currency || 'CAD')}</span>
              </span>
            </div>
          </div>
        ) : (
        <div className="rounded-xl border border-line overflow-hidden">
          <div className="overflow-x-auto">
            {/* Not in the ISS-0447 list: left as it was (not a fit table) until reviewed. */}
            <Table density="compact" fit={false}>
              <THead>
                <Tr>
                  {['#', 'Type', 'Tracking No', 'Other packages', 'Reference', 'Date', 'Description', 'Amount', 'Tax', ''].map((h) => (
                    <Th key={h} align={['Amount', 'Tax'].includes(h) ? 'right' : undefined}>{h}</Th>
                  ))}
                </Tr>
              </THead>
              <TBody>
                {lines.map((l, i) => (
                  <Tr key={l.key} className="align-top">
                    <Td className="text-xs text-fg-muted">{i + 1}</Td>
                    <Td>
                      <Select value={l.charge_type} onChange={(e) => updateLine(l.key, { charge_type: e.target.value as ChargeType })} selectSize="sm">
                        {Object.entries(CHARGE_TYPE_LABEL).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                      </Select>
                    </Td>
                    <Td><Input value={l.tracking_no} onChange={(e) => updateLine(l.key, { tracking_no: e.target.value })} inputSize="sm" className="w-40 font-mono" /></Td>
                    <Td><Input value={l.packages} onChange={(e) => updateLine(l.key, { packages: e.target.value })} placeholder="comma separated" inputSize="sm" className="w-40 font-mono" /></Td>
                    <Td><Input value={l.reference} onChange={(e) => updateLine(l.key, { reference: e.target.value })} inputSize="sm" className="w-28" /></Td>
                    <Td><Input type="date" value={l.ship_date} onChange={(e) => updateLine(l.key, { ship_date: e.target.value })} inputSize="sm" className="w-32" /></Td>
                    <Td><Input value={l.description} onChange={(e) => updateLine(l.key, { description: e.target.value })} inputSize="sm" className="w-56" /></Td>
                    <Td><Input type="number" step="0.01" value={l.amount} onChange={(e) => updateLine(l.key, { amount: e.target.value })} inputSize="sm" className="w-24 text-right font-mono" /></Td>
                    <Td><Input type="number" step="0.01" value={l.tax_amount} onChange={(e) => updateLine(l.key, { tax_amount: e.target.value })} inputSize="sm" className="w-20 text-right font-mono" /></Td>
                    <Td>
                      <IconButton variant="danger-ghost" size="icon-sm" type="button" onClick={() => setLines((ls) => ls.filter((x) => x.key !== l.key))}
                        disabled={lines.length === 1}
                        label="Remove line"
                        icon={<Trash2 className="h-3.5 w-3.5" />} />
                    </Td>
                  </Tr>
                ))}
              </TBody>
              <TFoot>
                <Tr className="bg-surface-subtle text-xs font-semibold">
                  <Td colSpan={7}>
                    <Button variant="link" type="button" onClick={() => setLines((ls) => [...ls, emptyLine()])}
                      className="gap-1">
                      <Plus className="h-3.5 w-3.5" /> Add line
                    </Button>
                  </Td>
                  <Td className={cn('px-3 py-2 text-right font-mono', amountOk ? 'text-fg' : 'text-danger-fg')}>{formatAmount(linesAmount, currency || 'CAD')}</Td>
                  <Td className={cn('px-3 py-2 text-right font-mono', taxOk ? 'text-fg' : 'text-warning-fg')}>{formatAmount(linesTax, currency || 'CAD')}</Td>
                  <Td />
                </Tr>
              </TFoot>
            </Table>
          </div>
        </div>
        )}

        <div className="flex flex-col gap-1.5">
          <label className="text-xs font-medium text-fg-secondary">Notes</label>
          <Textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)}
            className="w-full resize-none" />
        </div>

        {saveError && <p className="rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">{saveError}</p>}

        <div className={cn('flex justify-end gap-2', embedded && 'sticky bottom-0 -mx-1 border-t border-line-subtle bg-surface px-1 py-3')}>
          {queueLabel && embedded && <span className="mr-auto self-center text-xs text-fg-muted">{queueLabel}</span>}
          <Button variant="secondary" size="sm" onClick={onClose} disabled={saving}>Cancel</Button>
          <Button size="sm" onClick={save} disabled={saving || dup.duplicate || dup.checking}>
            {createInvoice.isPending ? 'Saving…' : uploadAttachment.isPending ? 'Attaching PDF…' : 'Save and match'}
          </Button>
        </div>
        {notice.dialog}
      </div>
  )
  if (embedded) return body
  return (
    // A step in progress: no Escape (ISS-0345). Its buttons stay in the step,
    // which is also shown inside the Upload Invoice page (embedded).
    <Modal open onClose={onClose} title={queueLabel ? `Check the Courier Invoice — ${queueLabel}` : 'Check the Courier Invoice'}
      description={`${carrier.name}${file ? ` · ${file.name}` : ' · entered by hand'}`}
      closeOnEscape={false} size="full" className="max-w-6xl">
      {body}
    </Modal>
  )
}

function CheckChip({ ok, okText, badText, soft = false }: { ok: boolean; okText: string; badText: string; soft?: boolean }) {
  return (
    <div className={cn('flex items-start gap-1.5 rounded-lg border px-3 py-2',
      ok ? 'border-success-line bg-success-soft text-success-fg'
        : soft ? 'border-warning-line bg-warning-soft text-warning-fg' : 'border-danger-line bg-danger-soft text-danger-fg')}>
      {ok ? <CheckCircle2 className="h-3.5 w-3.5 mt-px shrink-0" /> : <AlertTriangle className="h-3.5 w-3.5 mt-px shrink-0" />}
      <span>{ok ? okText : badText}</span>
    </div>
  )
}
