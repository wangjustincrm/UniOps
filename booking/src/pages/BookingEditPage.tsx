/**
 * BookingEditPage — /my/:id/edit
 *
 * Two modes:
 *   Single booking: same as before — date/time/room all editable, live precheck.
 *   Series mode (booking.series_id != null): banner shown, date hidden (pattern
 *     fixed per series), start/end time selects (HH:MM) prefilled from booking's
 *     local times, live precheck SKIPPED (server validates on submit),
 *     submit → PATCH /bookings/series/{series_id}.
 *
 * Prefill: prefers booking passed via location.state; falls back to fetching
 * /my list and finding by id. Not-found → back to /my.
 *
 * Room switch: native <select> populated from roomService.list().
 *
 * Live precheck (single mode only): same 400ms debounce as create, filters out
 * self-conflict.
 *
 * Submit: single → PATCH /bookings/:id → success → /my with note;
 *         series → PATCH /bookings/series/:series_id → success → /my with note;
 *         400 conflict → SuggestionPanel / occurrence conflict list.
 */
import { useState, useEffect, useRef, useCallback } from 'react'
import { useParams, useNavigate, useLocation } from 'react-router-dom'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { ArrowLeft, CheckCircle2, AlertCircle, Info } from 'lucide-react'
import { formatDate, formatTime, isoDateInZone, todayISO, wallClockToISO } from '@/lib/utils'
import { ApiError } from '@/lib/api'
import { bookingFormProblem } from '@/lib/bookingForm'
import {
  useBooking,
  useUpdateBooking,
  useUpdateSeries,
  usePrecheckBooking,
  useRoomList,
} from '@/services/api'
import type { BookingOut, DirectoryUserOut, RoomWithStatusOut } from '@/lib/types'
import type { PrecheckOut } from '@/services/api'
import { AttendeePicker } from '@/components/AttendeePicker'
import { SuggestionPanel } from '@/components/SuggestionPanel'
import { useBookingAuth } from '@/store/auth'

import { PageTitle, PageDescription, Button, FormField, Input, LoadingState, Section, Select, Spinner, Textarea, cardClass, useTabSaved } from '@uniops/shell'
import { cn } from '@/lib/utils'
// ── Time helpers ──────────────────────────────────────────────────────────────

function buildTimeOptions(startHour: number, endHour: number): string[] {
  const opts: string[] = []
  for (let h = startHour; h <= endHour; h++) {
    for (const m of [0, 15, 30, 45]) {
      if (h === endHour && m > 0) break
      opts.push(`${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`)
    }
  }
  return opts
}

const TIME_OPTIONS = buildTimeOptions(6, 23)

/** Shorthand wrappers in the plant time zone */
const isoToHM = (iso: string) => formatTime(iso)
const isoToDate = (iso: string) => isoDateInZone(new Date(iso))
const toISO = (date: string, time: string) => wallClockToISO(date, time)

// ── Form UI helpers (mirrors BookingCreatePage style) ─────────────────────────

// ── Occurrence conflict list (series conflict response) ───────────────────────

interface OccurrenceConflict {
  date: string
  conflicts: Array<{ id: string; title: string; starts_at: string; ends_at: string; organizer_name: string }>
}

function OccurrenceConflictList({ items }: { items: OccurrenceConflict[] }) {
  if (items.length === 0) return null
  return (
    <div className="rounded-md border border-danger-line bg-danger-soft p-4 space-y-3">
      <div className="flex items-center gap-2 text-sm font-medium text-danger-fg">
        <AlertCircle className="h-4 w-4 shrink-0" />
        Conflicts on the following dates:
      </div>
      <ul className="space-y-2">
        {items.map((oc) => (
          <li key={oc.date} className="text-sm text-danger-fg">
            <span className="font-medium">{formatDate(oc.date)}:</span>{' '}
            {oc.conflicts.map((c) => c.title).join(', ')}
          </li>
        ))}
      </ul>
      <p className="text-xs text-danger-fg">
        Please choose a different time or room that is free on all dates.
      </p>
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

interface LocationState {
  booking?: BookingOut
  successNote?: string
}

export default function BookingEditPage() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  // Leaving for My Bookings keeps this tab open: drop its unsaved mark
  // (UI-TAB-002, ISS-0392) once the change is saved or given up.
  const markSaved = useTabSaved()
  const location = useLocation()

  const currentUserId = useBookingAuth((s) => s.user?.id)

  // ── Resolve booking: prefer location.state, fall back to mine list ──────────
  const locationState = (location.state as LocationState | null) ?? {}
  const [booking, setBooking] = useState<BookingOut | null>(locationState.booking ?? null)
  const [notFound, setNotFound] = useState(false)

  // No router state (reload / pasted link): load it by id. This used to search
  // the latest-200 /bookings/mine window, so older bookings were "not found".
  const { data: fetched, isError: fetchFailed } = useBooking(id, !booking)
  useDocTabTitle(booking?.title && `Edit ${booking.title}`)

  useEffect(() => {
    if (booking) return   // already have it from location.state
    if (fetched) setBooking(fetched)
    else if (fetchFailed) setNotFound(true)
  }, [fetched, fetchFailed, booking])

  // ── Series mode detection ─────────────────────────────────────────────────
  const isSeries = !!(booking?.series_id)

  // ── Room list ────────────────────────────────────────────────────────────────
  const { data: rooms } = useRoomList()

  // ── Form state (initialised when booking resolves) ───────────────────────────
  const [title, setTitle]             = useState('')
  const [description, setDesc]        = useState('')
  const [date, setDate]               = useState('')
  const [startTime, setStart]         = useState('09:00')
  const [endTime, setEnd]             = useState('10:00')
  const [roomId, setRoomId]           = useState('')
  const [attendees, setAttendees]     = useState<DirectoryUserOut[]>([])
  const [attendeesTouched, setAttendeesTouched] = useState(false)
  const [formInitialised, setFormInit] = useState(false)

  useEffect(() => {
    if (!booking || formInitialised) return
    setTitle(booking.title)
    setDesc(booking.description ?? '')
    setDate(isoToDate(booking.starts_at))
    setStart(isoToHM(booking.starts_at))
    setEnd(isoToHM(booking.ends_at))
    setRoomId(booking.room_id)
    setAttendees([])
    setAttendeesTouched(false)
    setFormInit(true)
  }, [booking, formInitialised])

  // ── Precheck (single mode only) ───────────────────────────────────────────────
  const [conflictResult, setConflictResult] = useState<PrecheckOut | null>(null)
  const [occurrenceConflicts, setOccurrenceConflicts] = useState<OccurrenceConflict[]>([])
  const [precheckResult, setPrecheckResult] = useState<PrecheckOut | null>(null)
  const [precheckAvailable, setPrecheckAvailable] = useState(false)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const precheckSeqRef = useRef(0)

  const precheck = usePrecheckBooking()

  const hasWindow = !!(date && startTime && endTime && startTime < endTime)

  const runPrecheck = useCallback(() => {
    // Series mode: skip live precheck — server validates on submit
    if (isSeries) return
    if (!roomId || !hasWindow) {
      setPrecheckResult(null)
      setPrecheckAvailable(false)
      return
    }
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => {
      const seq = ++precheckSeqRef.current
      precheck.mutate(
        {
          room_id: roomId,
          starts_at: toISO(date, startTime),
          ends_at: toISO(date, endTime),
          attendee_count: attendees.length > 0 ? attendees.length : undefined,
        },
        {
          onSuccess: (data) => {
            if (seq !== precheckSeqRef.current) return
            const filteredConflicts = data.conflicts.filter((c) => c.id !== id)
            const filteredOccurrence = data.occurrence_conflicts.map((occ) => ({
              ...occ,
              conflicts: occ.conflicts.filter((c) => c.id !== id),
            })).filter((occ) => occ.conflicts.length > 0)
            const filtered: PrecheckOut = {
              ...data,
              conflicts: filteredConflicts,
              occurrence_conflicts: filteredOccurrence,
            }
            setPrecheckResult(filtered)
            const hasConflict =
              filteredConflicts.length > 0 || filteredOccurrence.length > 0
            setPrecheckAvailable(!hasConflict)
          },
          onError: () => {
            if (seq !== precheckSeqRef.current) return
            setPrecheckResult(null)
            setPrecheckAvailable(false)
          },
        },
      )
    }, 400)
  }, [isSeries, roomId, date, startTime, endTime, attendees.length, hasWindow, id, precheck])

  useEffect(() => {
    // The answer to an earlier Save was about the earlier values (as on the
    // booking form, ISS-0395).
    if (conflictResult) {
      setConflictResult(null)
      setOccurrenceConflicts([])
      setPrecheckResult(null)
      setPrecheckAvailable(false)
    }
    if (!formInitialised || isSeries) return
    runPrecheck()
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, startTime, endTime, roomId, attendees.length, formInitialised, isSeries])

  // ── Submit / conflict state ───────────────────────────────────────────────────
  const [formError, setFormError]       = useState<string | null>(null)

  const update = useUpdateBooking(id)
  const updateSeries = useUpdateSeries(booking?.series_id ?? undefined)

  const isPending = isSeries ? updateSeries.isPending : update.isPending

  // Block submit only when precheck has run and explicitly found a conflict (not merely "not yet checked")
  const precheckHasConflict =
    !isSeries &&
    precheckResult !== null &&
    (precheckResult.conflicts.length > 0 || precheckResult.occurrence_conflicts.length > 0)

  // Series mode: hasWindow uses start/end times only (no date required)
  const seriesHasWindow = !!(startTime && endTime && startTime < endTime)
  const effectiveHasWindow = isSeries ? seriesHasWindow : hasWindow

  const canSubmit = !!(
    title.trim() &&
    effectiveHasWindow &&
    roomId &&
    !isPending &&
    !precheckHasConflict
  )

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!canSubmit) return
    const problem = bookingFormProblem(title)
    setFormError(problem)
    if (problem) return
    setConflictResult(null)
    setOccurrenceConflicts([])

    if (isSeries && booking?.series_id) {
      // Series mode: build payload with only changed fields
      const payload: import('@/lib/types').SeriesUpdate = {}
      if (title.trim() !== (booking.title ?? '')) payload.title = title.trim()
      if (description.trim() !== (booking.description ?? '')) payload.description = description.trim() || null
      if (attendeesTouched) payload.attendee_ids = attendees.map((u) => u.id)
      if (roomId !== booking.room_id) payload.room_id = roomId

      // Time: compare against original local times
      const origStart = isoToHM(booking.starts_at)
      const origEnd = isoToHM(booking.ends_at)
      if (startTime !== origStart || endTime !== origEnd) {
        payload.start_time = startTime
        payload.end_time = endTime
      }

      updateSeries.mutate(payload, {
        onSuccess: () => {
          markSaved()
          navigate('/my', { state: { successNote: 'Series updated.' } })
        },
        onError: (err) => {
          if (
            err instanceof ApiError &&
            err.status === 400 &&
            Array.isArray((err.body as Record<string, unknown>)?.conflicts)
          ) {
            const body = err.body as unknown as PrecheckOut & { occurrence_conflicts?: OccurrenceConflict[] }
            setConflictResult(body)
            const occConflicts = (body.occurrence_conflicts as OccurrenceConflict[] | undefined) ?? []
            setOccurrenceConflicts(occConflicts)
          } else {
            setFormError((err as Error).message)
          }
        },
      })
    } else {
      // Single booking mode
      update.mutate(
        {
          title: title.trim(),
          description: description.trim() || null,
          ...(attendeesTouched ? { attendee_ids: attendees.map((u) => u.id) } : {}),
          room_id: roomId,
          starts_at: toISO(date, startTime),
          ends_at: toISO(date, endTime),
        },
        {
          onSuccess: () => {
            markSaved()
            navigate('/my', { state: { successNote: 'Booking updated.' } })
          },
          onError: (err) => {
            if (
              err instanceof ApiError &&
              err.status === 400 &&
              Array.isArray((err.body as Record<string, unknown>)?.conflicts)
            ) {
              setConflictResult(err.body as PrecheckOut)
            } else if (
              err instanceof ApiError &&
              err.status === 400 &&
              (err.body as Record<string, unknown>)?.detail === 'series_member_immutable'
            ) {
              setFormError('Recurring meeting occurrences cannot be edited individually.')
            } else {
              setFormError((err as Error).message)
            }
          },
        },
      )
    }
  }

  // Suggestion panel handlers (for single-booking PATCH conflict flow)
  function handlePickSlot(startsISO: string, endsISO: string) {
    setDate(isoToDate(startsISO))
    setStart(isoToHM(startsISO))
    setEnd(isoToHM(endsISO))
    setPrecheckResult(null)
    setConflictResult(null)
    setOccurrenceConflicts([])
  }

  function handlePickRoom(altRoom: RoomWithStatusOut) {
    setRoomId(altRoom.id)
    setConflictResult(null)
    setPrecheckResult(null)
    setOccurrenceConflicts([])
  }

  const activePrecheckResult = conflictResult ?? precheckResult
  const showConflict =
    activePrecheckResult &&
    (activePrecheckResult.conflicts.length > 0 || activePrecheckResult.occurrence_conflicts.length > 0)

  // ── Render: not found ────────────────────────────────────────────────────────
  if (notFound) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        <div className="max-w-2xl">
          <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
            <AlertCircle className="h-4 w-4" />
            Booking not found.
          </div>
          <BackLink to="/my"
            className="mt-4 flex items-center gap-1.5 text-sm text-fg-muted hover:text-fg-secondary"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to My Bookings
          </BackLink>
        </div>
        </div>
      </div>
    )
  }

  // ── Render: loading ──────────────────────────────────────────────────────────
  if (!booking || !formInitialised) {
    return (
      <LoadingState label="Loading booking…" className="h-full" />
    )
  }

  const today = todayISO()

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
      <div className="max-w-2xl space-y-6">
        {/* Back nav */}
        <BackLink to="/my"
          className="flex items-center gap-1.5 text-sm text-fg-muted hover:text-fg-secondary transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to My Bookings
        </BackLink>

        {/* Page title */}
        <div>
          <PageTitle>Edit Booking</PageTitle>
          <PageDescription>
            {isSeries
              ? 'Update details for your recurring series.'
              : 'Update details, time, or room. Attendees will receive an updated invite.'}
          </PageDescription>
        </div>

        {/* Series mode banner */}
        {isSeries && (
          <div className="flex items-start gap-3 rounded-md border border-info-line bg-info-soft px-4 py-3 text-sm text-info-fg">
            <Info className="h-4 w-4 shrink-0 mt-0.5" />
            <span>
              You are editing the entire series — changes apply to all upcoming occurrences.
              Past occurrences are not affected.
            </span>
          </div>
        )}

        {/* Form */}
        <form onSubmit={handleSubmit} className={cn(cardClass(), 'p-6 space-y-6')}>
          <Section title="Details" className="gap-4">
            <FormField label="Title" required>
              <Input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Meeting title…"
                autoFocus
              />
            </FormField>

            <FormField label="Description">
              <Textarea
                value={description}
                onChange={(e) => setDesc(e.target.value)}
                rows={3}
                placeholder="Optional agenda or notes…"
                className="resize-y"
              />
            </FormField>
          </Section>

          <Section title="Room" className="gap-4">
            <FormField label="Room" required>
              <Select
                value={roomId}
                onChange={(e) => setRoomId(e.target.value)}
                className="w-full"
              >
                {!rooms && (
                  <option value={booking.room_id}>
                    {booking.room_name} ({booking.room_code})
                  </option>
                )}
                {rooms?.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} ({r.code})
                  </option>
                ))}
              </Select>
            </FormField>
          </Section>

          <Section title="Time" className="gap-4">
            {/* Date input: hidden in series mode (pattern is fixed; date is per-occurrence) */}
            {!isSeries && (
              <FormField label="Date" required>
                <Input
                  type="date"
                  value={date}
                  min={today}
                  onChange={(e) => setDate(e.target.value)}
                />
              </FormField>
            )}

            <div className="grid grid-cols-2 gap-3">
              <FormField
                label="Start time"
                required
                hint={isSeries ? 'Applied to all upcoming occurrences' : undefined}
              >
                <Select
                  value={startTime}
                  onChange={(e) => {
                    const s = e.target.value
                    setStart(s)
                    // Keep the end the list shows (ISS-0452 E, as on New Booking).
                    if (endTime <= s) setEnd(TIME_OPTIONS.find((t) => t > s) ?? endTime)
                  }}
                  className="w-full"
                >
                  {TIME_OPTIONS.map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </Select>
              </FormField>
              <FormField label="End time" required>
                <Select
                  value={endTime}
                  onChange={(e) => setEnd(e.target.value)}
                  className="w-full"
                >
                  {TIME_OPTIONS.filter((t) => t > startTime).map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </Select>
              </FormField>
            </div>
          </Section>

          {/* Live precheck — single booking mode only */}
          {!isSeries && hasWindow && formInitialised && (
            <div>
              {precheck.isPending && (
                <div className="flex items-center gap-2 text-xs text-fg-muted">
                  <Spinner className="h-3 w-3" />
                  Checking availability…
                </div>
              )}
              {!precheck.isPending && precheckAvailable && !conflictResult && (
                <div className="flex items-center gap-2 rounded-md border border-success-line bg-success-soft px-3 py-2 text-sm text-success-fg">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  Room is available for the selected time.
                </div>
              )}
              {!precheck.isPending && showConflict && !isSeries && (
                <SuggestionPanel
                  conflicts={activePrecheckResult!.conflicts}
                  occurrenceConflicts={activePrecheckResult!.occurrence_conflicts}
                  suggestions={activePrecheckResult!.suggestions}
                  onPickSlot={handlePickSlot}
                  onPickRoom={handlePickRoom}
                />
              )}
            </div>
          )}

          {/* Series conflict: occurrence list */}
          {isSeries && occurrenceConflicts.length > 0 && (
            <OccurrenceConflictList items={occurrenceConflicts} />
          )}

          <Section title="Attendees" className="gap-4">
            <FormField
              label="Additional attendees"
              hint={
                booking.attendee_ids.length > 0
                  ? `Previously: ${booking.attendee_ids.length} attendee(s). Leave untouched to keep them, or re-add to replace the full list.`
                  : undefined
              }
            >
              <AttendeePicker
                value={attendees}
                onChange={(val) => { setAttendeesTouched(true); setAttendees(val) }}
                excludeUserId={currentUserId}
              />
            </FormField>
          </Section>

          {/* Form error */}
          {formError && (
            <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {formError}
            </div>
          )}

          {/* Submit */}
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="secondary" size="md"
              type="button"
              onClick={() => { markSaved(); navigate('/my') }}
             
            >
              Cancel
            </Button>
            <Button
              type="submit"
              size="md"
              disabled={!canSubmit}
              loading={isPending}
            >
              {isSeries ? 'Update Series' : 'Save Changes'}
            </Button>
          </div>
        </form>
      </div>
      </div>
    </div>
  )
}
