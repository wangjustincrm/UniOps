/**
 * BookingCreatePage — /rooms/:id/book
 *
 * Form: title, description, date+time, attendees, video conf, recurrence.
 * Live precheck (debounced 400ms) → green "Available" or SuggestionPanel.
 * Submit → 201 success toast + navigate /my | 400 conflict SuggestionPanel | 422 error.
 */
import { useState, useEffect, useRef, useCallback } from 'react'
import { useParams, useNavigate, useSearchParams } from 'react-router-dom'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { ArrowLeft, CheckCircle2, AlertCircle, Info } from 'lucide-react'
import { cn, formatTime, isoDateInZone, todayISO, wallClockToISO } from '@/lib/utils'
import { ApiError } from '@/lib/api'
import { bookingFormProblem, useCarriedDraft } from '@/lib/bookingForm'
import { useRoomDetail, usePrecheckBooking, useCreateBooking } from '@/services/api'
import type { DirectoryUserOut, SeriesSpec } from '@/lib/types'
import type { PrecheckOut } from '@/services/api'
import { AttendeePicker } from '@/components/AttendeePicker'
import { RecurrencePicker } from '@/components/RecurrencePicker'
import { SuggestionPanel } from '@/components/SuggestionPanel'
import type { RoomWithStatusOut } from '@/lib/types'
import { useBookingAuth } from '@/store/auth'

import { PageTitle, PageDescription, Button, Checkbox, FormField, Input, LoadingState, Section, Select, Spinner, Textarea, cardClass, useTabSaved, docTabTitle } from '@uniops/shell'
// ── Time options (15-min steps, 06:00–23:00) ──────────────────────────────────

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

/** Date+time (plant wall clock) → UTC ISO string */
const toISO = (date: string, time: string) => wallClockToISO(date, time)

/** UTC ISO → "HH:MM" in the plant time zone */
const isoToHM = (iso: string) => formatTime(iso)

/** UTC ISO → "YYYY-MM-DD" in the plant time zone */
const isoToDate = (iso: string) => isoDateInZone(new Date(iso))

// ── Toast (simple inline) ─────────────────────────────────────────────────────

interface ToastState { message: string; type: 'success' | 'error' }

// ── Main page ─────────────────────────────────────────────────────────────────

export default function BookingCreatePage() {
  const { id: roomId } = useParams<{ id: string }>()
  const navigate = useNavigate()
  // This tab stays open when the page moves on: drop its unsaved mark
  // (UI-TAB-002, ISS-0392) once the booking is made, handed to another room
  // or given up.
  const markSaved = useTabSaved()
  const [searchParams] = useSearchParams()

  // Current user id — used to exclude organizer from the attendee picker
  const currentUserId = useBookingAuth((s) => s.user?.id)

  const { data: room, isLoading: roomLoading } = useRoomDetail(roomId)
  useDocTabTitle(docTabTitle('Room', { loading: roomLoading, found: !!room, number: room?.name, prefix: 'Book ' }))

  // ── Form state ──────────────────────────────────────────────────────────────
  const today = todayISO()

  // Prefill from query params (from RoomsPage/RoomDetailPage)
  const startParam = searchParams.get('start')
  const endParam   = searchParams.get('end')

  const [title, setTitle]       = useState('')
  const [description, setDesc]  = useState('')
  const [date, setDate]         = useState(() => {
    if (startParam) return isoToDate(startParam)
    return today
  })
  const [startTime, setStart]   = useState(() => {
    if (startParam) return isoToHM(startParam)
    return '09:00'
  })
  const [endTime, setEnd]       = useState(() => {
    if (endParam) return isoToHM(endParam)
    return '10:00'
  })
  const [attendees, setAttendees]   = useState<DirectoryUserOut[]>([])
  const [needsVideo, setNeedsVideo] = useState(false)
  const [series, setSeries]         = useState<SeriesSpec | null>(null)

  // Take over the form of the page this room was picked on (BK-SUG-04). An
  // effect, not initial values: the tab of this room may be open already.
  const carried = useCarriedDraft((s) => s.carried)
  const dropCarried = useCarriedDraft((s) => s.drop)
  const carryDraft = useCarriedDraft((s) => s.carry)
  const [formVersion, setFormVersion] = useState(0)  // remounts RecurrencePicker (own state)
  useEffect(() => {
    if (!carried || carried.roomId !== roomId) return
    const d = carried.draft
    setTitle(d.title)
    setDesc(d.description)
    setDate(d.date)
    setStart(d.startTime)
    setEnd(d.endTime)
    setAttendees(d.attendees)
    setNeedsVideo(d.needsVideoConf)
    setSeries(d.series)
    setFormVersion((n) => n + 1)
    dropCarried()
  }, [carried, roomId, dropCarried])

  // ── Precheck ────────────────────────────────────────────────────────────────
  const [precheckResult, setPrecheckResult] = useState<PrecheckOut | null>(null)
  const [precheckAvailable, setPrecheckAvailable] = useState(false)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // B4: Sequence counter to discard stale out-of-order precheck responses
  const precheckSeqRef = useRef(0)

  const precheck = usePrecheckBooking()
  const create   = useCreateBooking()

  // ── Toast ───────────────────────────────────────────────────────────────────
  const [toast, setToast] = useState<ToastState | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [conflictResult, setConflictResult] = useState<PrecheckOut | null>(null)
  const [truncatedNotice, setTruncatedNotice] = useState(false)

  const hasWindow = date && startTime && endTime && startTime < endTime

  // Debounced precheck trigger
  const runPrecheck = useCallback(() => {
    if (!roomId || !hasWindow) {
      setPrecheckResult(null)
      setPrecheckAvailable(false)
      return
    }
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => {
      // B4: capture sequence number before the async call; discard results from stale calls
      const seq = ++precheckSeqRef.current
      precheck.mutate(
        {
          room_id: roomId,
          starts_at: toISO(date, startTime),
          ends_at: toISO(date, endTime),
          attendee_count: attendees.length > 0 ? attendees.length : undefined,
          series: series ?? undefined,
        },
        {
          onSuccess: (data) => {
            if (seq !== precheckSeqRef.current) return  // discard stale response
            setPrecheckResult(data)
            const hasConflict = data.conflicts.length > 0 || data.occurrence_conflicts.length > 0
            setPrecheckAvailable(!hasConflict)
          },
          onError: () => {
            if (seq !== precheckSeqRef.current) return  // discard stale response
            setPrecheckResult(null)
            setPrecheckAvailable(false)
          },
        },
      )
    }, 400)
  }, [roomId, date, startTime, endTime, attendees.length, series, hasWindow, precheck])

  // Trigger precheck on relevant field changes. The number of attendees is one:
  // the rooms are sorted for it (BK-SUG-03, ISS-0395).
  useEffect(() => {
    // The answer to an earlier Book Room was about the earlier values (BK-BOOK-09).
    if (conflictResult) {
      setConflictResult(null)
      setPrecheckResult(null)
      setPrecheckAvailable(false)
    }
    runPrecheck()
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current)
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, startTime, endTime, series, roomId, attendees.length])

  // ── Video conf guard ────────────────────────────────────────────────────────
  const roomHasVideo = room?.equipment.includes('video_conf') ?? false
  // If needs_video_conf is checked but room lacks it → disable submit
  const videoConflict = needsVideo && !roomHasVideo

  // ── Submit ──────────────────────────────────────────────────────────────────
  const canSubmit = !!(
    title.trim() &&
    hasWindow &&
    roomId &&
    !videoConflict &&
    !create.isPending
  )

  // Why Book Room is grey, every reason that applies (ISS-0452 E).
  const submitBlockers = [
    !title.trim() && 'Enter a title.',
    !hasWindow && 'Pick an end time after the start time.',
    videoConflict && 'This room has no video conferencing.',
  ].filter((r): r is string => !!r)

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    if (!canSubmit || !roomId) return
    const problem = bookingFormProblem(title, series)
    setFormError(problem)
    if (problem) return
    setConflictResult(null)
    setTruncatedNotice(false)

    create.mutate(
      {
        room_id: roomId,
        title: title.trim(),
        description: description.trim() || null,
        attendee_ids: attendees.map((u) => u.id),
        starts_at: toISO(date, startTime),
        ends_at: toISO(date, endTime),
        needs_video_conf: needsVideo,
        series: series ?? null,
      },
      {
        onSuccess: (data) => {
          if (data.series_truncated) setTruncatedNotice(true)
          setToast({ message: `Booked! ${data.bookings.length} booking${data.bookings.length !== 1 ? 's' : ''} created.`, type: 'success' })
          markSaved()
          setTimeout(() => navigate('/my'), 1500)
        },
        onError: (err) => {
          // B3: structural check — any 400 with a conflicts array is a booking conflict,
          // regardless of the exact detail string the server sends.
          if (
            err instanceof ApiError &&
            err.status === 400 &&
            Array.isArray((err.body as any)?.conflicts)
          ) {
            setConflictResult(err.body as PrecheckOut)
          } else {
            setFormError((err as Error).message)
          }
        },
      },
    )
  }

  // ── Suggestion handlers ─────────────────────────────────────────────────────

  function handlePickSlot(startsISO: string, endsISO: string) {
    setDate(isoToDate(startsISO))
    setStart(isoToHM(startsISO))
    setEnd(isoToHM(endsISO))
    setPrecheckResult(null)
    setConflictResult(null)
  }

  function handlePickRoom(altRoom: RoomWithStatusOut) {
    // To that room's booking page, with this form
    carryDraft(altRoom.id, {
      title, description, date, startTime, endTime, attendees, needsVideoConf: needsVideo, series,
    })
    markSaved()
    navigate(`/rooms/${altRoom.id}/book`)
  }

  // ── Derived display state ───────────────────────────────────────────────────
  const activePrecheckResult = conflictResult ?? precheckResult
  const showConflict = activePrecheckResult &&
    (activePrecheckResult.conflicts.length > 0 || activePrecheckResult.occurrence_conflicts.length > 0)

  // ── Render: loading / error for room ───────────────────────────────────────
  if (roomLoading) {
    return (
      <LoadingState label="Loading room…" className="h-full" />
    )
  }

  if (!room) {
    return (
      <div className="h-full overflow-y-auto">
        <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        <div className="max-w-2xl">
          <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-4 py-3 text-sm text-danger-fg">
            <AlertCircle className="h-4 w-4" />
            Room not found.
          </div>
        </div>
        </div>
      </div>
    )
  }

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
      <div className="max-w-2xl space-y-6">
        {/* Back nav */}
        <BackLink to={`/rooms/${roomId}`}
          className="flex items-center gap-1.5 text-sm text-fg-muted hover:text-fg-secondary transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to {room.name}
        </BackLink>

        {/* Toast */}
        {toast && (
          <div className={cn(
            'flex items-center gap-2 rounded-md border px-4 py-3 text-sm',
            toast.type === 'success'
              ? 'border-success-line bg-success-soft text-success-fg'
              : 'border-danger-line bg-danger-soft text-danger-fg',
          )}>
            {toast.type === 'success'
              ? <CheckCircle2 className="h-4 w-4 shrink-0" />
              : <AlertCircle className="h-4 w-4 shrink-0" />}
            {toast.message}
          </div>
        )}

        {/* Truncated series notice */}
        {truncatedNotice && (
          <div className="flex items-start gap-2 rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-sm text-warning-fg">
            <Info className="h-4 w-4 shrink-0 mt-0.5" />
            Series shortened to fit the booking window.
          </div>
        )}

        {/* Page title */}
        <div>
          <PageTitle>Book {room.name}</PageTitle>
          <PageDescription>
            {[room.floor, room.area].filter(Boolean).join(' · ')}
            {room.capacity > 0 && ` · Capacity: ${room.capacity}`}
          </PageDescription>
        </div>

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

          <Section title="Time" className="gap-4">
            <FormField label="Date" required>
              <Input
                type="date"
                value={date}
                min={today}
                onChange={(e) => setDate(e.target.value)}
              />
            </FormField>

            <div className="grid grid-cols-2 gap-3">
              <FormField label="Start time" required>
                <Select
                  value={startTime}
                  onChange={(e) => {
                    const s = e.target.value
                    setStart(s)
                    // The End list only offers times after the start. An end
                    // no longer in it showed the first offered time (15:15)
                    // while the form still held the old one, so Book Room
                    // stayed grey with no reason (ISS-0452 E): hold what is shown.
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

          {/* Live precheck status */}
          {hasWindow && (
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
              {!precheck.isPending && showConflict && (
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

          <Section title="Attendees" className="gap-4">
            {/* B6: exclude organizer (current user) — they are auto-included server-side */}
            <AttendeePicker value={attendees} onChange={setAttendees} excludeUserId={currentUserId} />
          </Section>

          <Section title="Options" className="gap-4">
            {/* Video conference */}
            <label className="flex items-start gap-3 cursor-pointer">
              <Checkbox
               
                checked={needsVideo}
                disabled={!roomHasVideo && !needsVideo}
                onChange={(e) => setNeedsVideo(e.target.checked)}
                className="mt-0.5"
              />
              <span>
                <span className={cn('text-sm font-medium', !roomHasVideo ? 'text-fg-muted' : 'text-fg-secondary')}>
                  Needs video conference
                </span>
                {!roomHasVideo && (
                  <span className="ml-2 text-xs text-fg-muted">(room has no video equipment)</span>
                )}
              </span>
            </label>
            {videoConflict && (
              <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-xs text-danger-fg">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                This room does not have video conferencing. Please uncheck or choose a room with video equipment.
              </div>
            )}
          </Section>

          <Section title="Recurrence" className="gap-4">
            <RecurrencePicker key={formVersion} value={series} onChange={setSeries} />
          </Section>

          {/* Form-level error */}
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
              onClick={() => { markSaved(); navigate(`/rooms/${roomId}`) }}
             
            >
              Cancel
            </Button>
            <Button
              type="submit"
              size="md"
              disabled={!canSubmit}
              disabledReason={submitBlockers.join(' ') || undefined}
              loading={create.isPending}
            >
              {series ? 'Book Series' : 'Book Room'}
            </Button>
          </div>
        </form>
      </div>
      </div>
    </div>
  )
}
