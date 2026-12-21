import { useState, useEffect } from 'react'
import { useReplaceTab, Button, Checkbox, Input, Select, TBody, TFoot, THead, Table, Td, Th, Tr, Card, TableScroll } from '@uniops/shell'
import { oaRoutes } from '@/app/routes'
import { useQuery } from '@tanstack/react-query'
import { Plus, Trash2, AlertTriangle } from 'lucide-react'
import { formatAmount, todayLocal } from '@/lib/utils'
import { useEditableClaim, useSaveClaim, type EditableFormProps } from '@/lib/editableClaim'
import { ErrorBanner } from '@/components/ui/ErrorBanner'
import { api } from '@/lib/api'
import { CardField } from '@/components/LineCardField'
import { LINE_TABLE_QUERY, useMediaQuery } from '@/lib/useMediaQuery'
import {
  emptyTripFields, isBlankTrip, lineMessage, missingTripFields, useJumpToFirstInvalid, type TripField,
} from '@/lib/lineValidation'

// ── Types ─────────────────────────────────────────────────────────────────────

interface Policy {
  mileage_rate_per_km: number
  mileage_budget_account_id: string | null
  max_km_per_claim: number
}

interface TripItem {
  trip_number: number
  trip_date: string
  from_location: string
  to_location: string
  purpose: string
  is_round_trip: boolean
  distance_km: string
  rate_per_km: string
  amount: string
  budget_account_id: string | null
  budget_account_code: string | null
  budget_account_name: string | null
  _emptyWhenSaved?: TripField[]   // see CheckedTrip in lib/lineValidation
}

// ── Helpers ───────────────────────────────────────────────────────────────────

const today = todayLocal

function calcAmount(km: string, rate: string, roundTrip: boolean): string {
  const k = parseFloat(km), r = parseFloat(rate)
  if (isNaN(k) || isNaN(r)) return '0.00'
  return ((roundTrip ? 2 : 1) * k * r).toFixed(2)
}

function emptyTrip(n: number, rate: string, accountId: string | null, code: string | null, name: string | null): TripItem {
  return {
    trip_number: n,
    trip_date: today(),
    from_location: '',
    to_location: '',
    purpose: '',
    is_round_trip: false,
    distance_km: '',
    rate_per_km: rate,
    amount: '0.00',
    budget_account_id: accountId,
    budget_account_code: code,
    budget_account_name: name,
  }
}

// ── Page ──────────────────────────────────────────────────────────────────────

export default function MilCreatePage({ editClaimId }: EditableFormProps = {}) {
  const replaceTab = useReplaceTab(oaRoutes)
  const { claim: editing, isLoading: loadingClaim, error: loadError } = useEditableClaim(editClaimId)

  const { data: policy } = useQuery<Policy>({
    queryKey: ['expense-policy'],
    queryFn: () => api.get<Policy>('/api/v1/policy'),
  })

  const rate = policy?.mileage_rate_per_km?.toString() ?? '0.72'
  const maxKm = policy?.max_km_per_claim ?? 2000
  const defaultAccountId = policy?.mileage_budget_account_id ?? null

  const [submissionDate, setSubmissionDate] = useState(today())
  const [notes, setNotes] = useState('')
  const [vehicleDesc, setVehicleDesc] = useState('')
  const [vehicleOwnedBy, setVehicleOwnedBy] = useState('self')
  const [trips, setTrips] = useState<TripItem[]>([
    emptyTrip(1, rate, defaultAccountId, null, null),
  ])

  // Prefill from the claim being edited. Keyed on the id: react-query returns a
  // fresh object each refetch, and re-running on every one would discard edits
  // in progress.
  useEffect(() => {
    if (!editing) return
    setSubmissionDate(editing.submission_date)
    setNotes(editing.notes ?? '')
    setVehicleDesc(editing.vehicle_description ?? '')
    setVehicleOwnedBy(editing.vehicle_owned_by ?? 'self')
    if (editing.trip_items.length) {
      setTrips(editing.trip_items.map((t, i) => ({
        trip_number: i + 1,
        trip_date: t.trip_date,
        from_location: t.from_location,
        to_location: t.to_location,
        purpose: t.purpose,
        is_round_trip: t.is_round_trip,
        distance_km: String(t.distance_km),
        rate_per_km: String(t.rate_per_km),
        amount: String(t.amount),
        budget_account_id: t.budget_account_id,
        budget_account_code: t.budget_account_code,
        budget_account_name: t.budget_account_name,
        _emptyWhenSaved: emptyTripFields({
          trip_date: t.trip_date, from_location: t.from_location, to_location: t.to_location,
          purpose: t.purpose, distance_km: String(t.distance_km),
        }),
      })))
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing?.id])

  // policy 到达后，回填仍是默认费率/无科目的行（费率非用户可编辑字段，统一按组织费率）
  useEffect(() => {
    if (!policy) return
    setTrips((prev) => prev.map((t) => {
      const patch: Partial<TripItem> = {}
      if (t.rate_per_km !== rate) patch.rate_per_km = rate
      if (t.budget_account_id == null && defaultAccountId != null) patch.budget_account_id = defaultAccountId
      if (!Object.keys(patch).length) return t
      const merged = { ...t, ...patch }
      merged.amount = calcAmount(merged.distance_km, merged.rate_per_km, merged.is_round_trip)
      return merged
    }))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [policy])

  // Sync rate when policy loads
  const currentRate = rate

  const updateTrip = (idx: number, patch: Partial<TripItem>) => {
    setTrips((prev) => {
      const next = [...prev]
      const updated = { ...next[idx], ...patch }
      // Recalculate amount if km or rate changed
      if ('distance_km' in patch || 'is_round_trip' in patch) {
        updated.amount = calcAmount(
          'distance_km' in patch ? (patch.distance_km ?? updated.distance_km) : updated.distance_km,
          updated.rate_per_km,
          'is_round_trip' in patch ? (patch.is_round_trip ?? updated.is_round_trip) : updated.is_round_trip,
        )
      }
      next[idx] = updated
      return next
    })
  }

  const totalKm = trips.reduce((s, t) => {
    const km = parseFloat(t.distance_km) || 0
    return s + (t.is_round_trip ? km * 2 : km)
  }, 0)
  const totalAmount = trips.reduce((s, t) => s + (parseFloat(t.amount) || 0), 0)
  const isOverMaxKm = totalKm > maxKm

  const createMutation = useSaveClaim(editClaimId, (id) => replaceTab(`/expenses/${id}`))
  // A missing trip or vehicle is named above the form's end, in the page
  // (ISS-0339: was the browser's alert()).
  const [formError, setFormError] = useState<string | null>(null)
  // Set by a save refused for missing trip fields; from then on the red
  // outlines and messages follow the form, as on General Expense.
  const [showTripErrors, setShowTripErrors] = useState(false)
  const jumpToFirstInvalid = useJumpToFirstInvalid()
  // Blank trips are left out of the save; every other trip is saved or the
  // save is refused — never dropped (ISS-0390).
  const keptTrips = trips.filter((t) => !isBlankTrip(t))
  const tripMissing = (t: TripItem): TripField[] =>
    showTripErrors && !isBlankTrip(t) ? missingTripFields(t) : []
  const tripIssues = trips.flatMap((t, idx) => {
    const missing = tripMissing(t)
    return missing.length ? [lineMessage(`Trip ${idx + 1}`, missing)] : []
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setFormError(null)
    if (keptTrips.length === 0) return setFormError('Add at least one trip')
    if (!vehicleDesc.trim()) return setFormError('Vehicle description is required')
    if (keptTrips.some((t) => missingTripFields(t).length)) {
      setShowTripErrors(true)
      jumpToFirstInvalid()
      return
    }

    createMutation.mutate({
      claim_type: 'MIL',
      submission_date: submissionDate,
      currency: 'CAD',
      notes: notes || null,
      purpose: 'Mileage reimbursement',
      vehicle_description: vehicleDesc,
      vehicle_owned_by: vehicleOwnedBy,
      line_items: [],
      trip_items: keptTrips.map((t, i) => ({
        trip_number: i + 1,
        trip_date: t.trip_date,
        from_location: t.from_location,
        to_location: t.to_location,
        purpose: t.purpose,
        is_round_trip: t.is_round_trip,
        distance_km: parseFloat(t.distance_km).toFixed(2),
        rate_per_km: parseFloat(t.rate_per_km).toFixed(4),
        amount: parseFloat(t.amount).toFixed(2),
        budget_account_id: t.budget_account_id,
        budget_account_code: t.budget_account_code,
        budget_account_name: t.budget_account_name,
      })),
    })
  }

  // One trip's controls, used by both the desktop table row and the phone
  // card (ISS-0255), so both share one set of handlers.
  const wide = useMediaQuery(LINE_TABLE_QUERY)
  const renderTrip = (trip: TripItem, idx: number, missing = tripMissing(trip)) => ({
    date: (
      <Input inputSize="sm"
        type="date"
        value={trip.trip_date}
        onChange={(e) => updateTrip(idx, { trip_date: e.target.value })}
        error={missing.includes('trip_date')}
        className="w-full"
      />
    ),
    from: (
      <Input inputSize="sm"
        type="text"
        value={trip.from_location}
        onChange={(e) => updateTrip(idx, { from_location: e.target.value })}
        error={missing.includes('from_location')}
        placeholder="Starting location"
        className="w-full"
      />
    ),
    to: (
      <Input inputSize="sm"
        type="text"
        value={trip.to_location}
        onChange={(e) => updateTrip(idx, { to_location: e.target.value })}
        error={missing.includes('to_location')}
        placeholder="Destination"
        className="w-full"
      />
    ),
    purpose: (
      <Input inputSize="sm"
        type="text"
        value={trip.purpose}
        onChange={(e) => updateTrip(idx, { purpose: e.target.value })}
        error={missing.includes('purpose')}
        placeholder="Business reason"
        className="w-full"
      />
    ),
    roundTrip: (
      <Checkbox
       
        checked={trip.is_round_trip}
        onChange={(e) => updateTrip(idx, { is_round_trip: e.target.checked })}
       
      />
    ),
    km: (
      <Input inputSize="sm"
        type="number"
        step="0.1"
        min="0"
        value={trip.distance_km}
        onChange={(e) => updateTrip(idx, { distance_km: e.target.value })}
        error={missing.includes('distance_km')}
        placeholder="0.0"
        className="w-full text-right font-mono"
      />
    ),
    amount: (
      <div className="rounded bg-surface-subtle px-2 py-1.5 text-xs text-right font-mono text-fg-secondary">
        {parseFloat(trip.amount) > 0 ? formatAmount(parseFloat(trip.amount)) : '—'}
      </div>
    ),
    remove: trips.length > 1 ? (
      <Button variant="danger-ghost" size="icon-xs"
        type="button"
        aria-label={`Remove line ${idx + 1}`}
        onClick={() => setTrips((prev) => prev.filter((_, i) => i !== idx).map((t, i) => ({ ...t, trip_number: i + 1 })))}
       
      >
        <Trash2 className="h-3.5 w-3.5" />
      </Button>
    ) : null,
  })

  if (loadingClaim) {
    return <div className="p-8 text-sm text-fg-muted">Loading claim…</div>
  }
  if (loadError) {
    return <ErrorBanner message={loadError.message} />
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-6 max-w-5xl">
      {/* Page header — wraps on a phone instead of squeezing the buttons (ISS-0224) */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-fg">
            {editing ? `Edit ${editing.claim_number}` : 'New Mileage Claim'}
          </h1>
          <p className="mt-0.5 text-sm text-fg-muted">Personal vehicle reimbursement at {formatAmount(currentRate, 'CAD', { decimals: 4 })}/km</p>
        </div>
        <div className="flex shrink-0 gap-2">
          <Button type="button" variant="secondary" size="sm" className="whitespace-nowrap"
                  onClick={() => replaceTab(editing ? `/expenses/${editing.id}` : '/expenses')}>
            Cancel
          </Button>
          <Button type="submit" size="sm" disabled={createMutation.isPending} className="whitespace-nowrap">
            {createMutation.isPending ? 'Saving…' : editing ? 'Save Changes' : 'Save as Draft'}
          </Button>
        </div>
      </div>

      {/* Claim header */}
      <Card className="p-5">
        <h2 className="mb-4 text-sm font-semibold text-fg-secondary">Claim Details</h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-fg-secondary">Submission Date</label>
            <Input
              type="date"
              value={submissionDate}
              onChange={(e) => setSubmissionDate(e.target.value)}
              required
              className="w-full"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-fg-secondary">Notes</label>
            <Input
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Optional"
              className="w-full"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-fg-secondary">Vehicle Description <span className="text-danger-fg">*</span></label>
            <Input
              type="text"
              value={vehicleDesc}
              onChange={(e) => setVehicleDesc(e.target.value)}
              placeholder="e.g. 2022 Honda Civic"
              required
              className="w-full"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-fg-secondary">Vehicle Owned By</label>
            <Select
              value={vehicleOwnedBy}
              onChange={(e) => setVehicleOwnedBy(e.target.value)}
              className="w-full"
            >
              <option value="self">Self</option>
              <option value="company">Company</option>
            </Select>
          </div>
        </div>
      </Card>

      {/* Over-km warning */}
      {isOverMaxKm && (
        <div className="flex items-start gap-3 rounded-lg border border-warning-line bg-warning-soft px-4 py-3 text-sm text-warning-fg">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>
            Total distance ({totalKm.toFixed(1)} km) exceeds the {maxKm.toLocaleString()} km policy limit.
            Finance Manager will review this claim.
          </span>
        </div>
      )}

      {/* Trip log */}
      <Card className="overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line-subtle px-5 py-3">
          <h2 className="text-sm font-semibold text-fg-secondary">Trip Log</h2>
          <span className="text-xs text-fg-muted">Rate: {formatAmount(currentRate, 'CAD', { decimals: 4 })}/km</span>
        </div>

        {/* A table from lg up; below that each trip is a card with its fields
            stacked full width (ISS-0255). Both use the same renderTrip()
            controls, so state and handlers are shared. */}
        {wide && (
        <TableScroll scroll="x" bare>
          <Table density="compact" fit>
            <THead>
              <Tr>
                <Th className="w-8">#</Th>
                <Th className="w-32">Date</Th>
                <Th>From</Th>
                <Th>To</Th>
                <Th>Purpose</Th>
                <Th align="center" className="w-20">Round Trip</Th>
                <Th align="right" className="w-24">km</Th>
                <Th align="right" className="w-28">Amount</Th>
                <Th pin="end" className="w-8" />
              </Tr>
            </THead>
            <TBody>
              {trips.map((trip, idx) => {
                const f = renderTrip(trip, idx)
                return (
                  <Tr key={idx}>
                    <Td className="text-xs text-fg-muted font-mono">{idx + 1}</Td>
                    <Td>{f.date}</Td>
                    <Td>{f.from}</Td>
                    <Td>{f.to}</Td>
                    <Td>{f.purpose}</Td>
                    <Td align="center">{f.roundTrip}</Td>
                    <Td>{f.km}</Td>
                    <Td>{f.amount}</Td>
                    <Td pin="end">{f.remove}</Td>
                  </Tr>
                )
              })}
            </TBody>

            <TFoot>
              <Tr className="border-t-2 bg-surface-subtle">
                <Td colSpan={6} className="text-xs font-semibold text-fg-secondary">Total</Td>
                <Td align="right" className="text-xs font-mono font-semibold">{totalKm.toFixed(1)} km</Td>
                <Td align="right" className="text-xs font-mono font-semibold text-primary-700">
                  {formatAmount(totalAmount)}
                </Td>
                <Td pin="end" className="bg-surface-subtle" />
              </Tr>
            </TFoot>
          </Table>
        </TableScroll>
        )}

        {/* Phone / tablet: one card per trip */}
        {!wide && (
        <div className="flex flex-col gap-3 p-3">
          {trips.map((trip, idx) => {
            const f = renderTrip(trip, idx)
            return (
              <div key={idx} className="rounded-lg border border-line p-3">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-semibold text-fg-secondary">Line {idx + 1}</span>
                  {f.remove}
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <CardField label="Date">{f.date}</CardField>
                  <CardField label="From">{f.from}</CardField>
                  <CardField label="To">{f.to}</CardField>
                  <CardField label="Purpose">{f.purpose}</CardField>
                  <CardField label="km">{f.km}</CardField>
                  <CardField label="Amount">{f.amount}</CardField>
                  <label className="flex items-center gap-2 text-xs text-fg-secondary">
                    {f.roundTrip}
                    Round trip
                  </label>
                </div>
              </div>
            )
          })}
          <div className="flex justify-between rounded-lg border border-line bg-surface-subtle px-3 py-2 text-xs font-semibold text-fg-secondary">
            <span>Total</span>
            <span className="font-mono">
              {totalKm.toFixed(1)} km · <span className="text-primary-700">{formatAmount(totalAmount)}</span>
            </span>
          </div>
        </div>
        )}

        <div className="border-t border-line-subtle p-3">
          <Button variant="link"
            type="button"
            onClick={() => setTrips((prev) => [...prev, emptyTrip(prev.length + 1, currentRate, defaultAccountId, null, null)])}
            className="text-xs"
          >
            <Plus className="h-3.5 w-3.5" />
            Add trip
          </Button>
        </div>
      </Card>

      {/* Missing trip fields — one message per trip, live until fixed */}
      {tripIssues.length > 0 && (
        <div role="alert" data-line-issues className="flex items-start gap-2 rounded-lg border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-medium">Complete these trips before saving:</p>
            <ul className="mt-1 list-disc pl-5">
              {tripIssues.map((m) => <li key={m}>{m}</li>)}
            </ul>
          </div>
        </div>
      )}

      {/* Error */}
      {(formError || createMutation.isError) && (
        <div role="alert" className="rounded-lg border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
          {formError ?? (createMutation.error as Error).message}
        </div>
      )}
      {createMutation.dialog}
    </form>
  )
}
