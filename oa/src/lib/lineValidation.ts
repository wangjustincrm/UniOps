// Per-line required-field check shared by the General Expense (EXP) and Travel
// Expense (TRV) forms, so both say the same thing about a missing field.
//
// EXP used to filter out any line missing a description, budget account or net
// amount and save the rest without a word, while the scanned receipt of the
// dropped line was still attached (ISS-0193). TRV said only "All lines must
// have a budget account" with no line named (ISS-0201). Now the save is blocked
// and each message names the line and the field, e.g.
//   "Line 2: select a Budget Account"
//   "Meals — Lunch, line 1: select a Budget Account"
// and the page outlines the missing fields in red.

import { useCallback, useEffect, useState } from 'react'

export type LineField = 'description' | 'budget_account_id' | 'net_amount'

export interface CheckedLine {
  description: string
  budget_account_id: string
  net_amount: string
  _file?: File | null
}

// ── Mileage trips ────────────────────────────────────────────────────────────
// Date, From, To, Purpose and the distance are required (OA.md §5.1). A trip
// without From used to be left out of the save with no message (ISS-0390).

export type TripField = 'trip_date' | 'from_location' | 'to_location' | 'purpose' | 'distance_km'

export type CheckedTrip = Record<TripField, string> & {
  /** Fields that were already empty on the saved claim: an old claim without
   *  them can still be opened and saved. */
  _emptyWhenSaved?: TripField[]
}

const TRIP_FIELDS: TripField[] = ['trip_date', 'from_location', 'to_location', 'purpose', 'distance_km']

/** A trip nobody has started: left out of the save, like a blank line. */
export function isBlankTrip(t: CheckedTrip): boolean {
  return !t.from_location.trim() && !t.to_location.trim() && !t.purpose.trim() && !t.distance_km.trim()
}

/** The empty fields of a trip. 0 km counts as filled in: a draft may hold it,
 *  submitting it is refused by the server (ISS-0404). */
export function emptyTripFields(t: Record<TripField, string>): TripField[] {
  return TRIP_FIELDS.filter((f) =>
    f === 'distance_km' ? isNaN(parseFloat(t.distance_km)) : !t[f].trim())
}

/** The required fields the user still has to fill in. */
export function missingTripFields(t: CheckedTrip): TripField[] {
  return emptyTripFields(t).filter((f) => !t._emptyWhenSaved?.includes(f))
}

const ASK: Record<LineField | TripField, string> = {
  trip_date: 'enter the Date',
  from_location: 'enter From',
  to_location: 'enter To',
  purpose: 'enter the Purpose',
  distance_km: 'enter the km',
  description: 'enter a Description',
  budget_account_id: 'select a Budget Account',
  net_amount: 'enter the Net amount',
}

/**
 * A line nobody has started: no description, account, amount or receipt.
 * "Add line item" makes such lines, and the General Expense form opens with
 * one, so a blank line is left out of the save instead of being refused —
 * there is nothing on it to lose.
 */
export function isBlankLine(l: CheckedLine): boolean {
  return !l.description.trim() && !l.budget_account_id && !l.net_amount.trim() && !l._file
}

/** Which of `required` the line is missing. */
export function missingFields(l: CheckedLine, required: LineField[]): LineField[] {
  return required.filter((f) => {
    if (f === 'net_amount') return l.net_amount.trim() === '' || isNaN(parseFloat(l.net_amount))
    return !String(l[f] ?? '').trim()
  })
}

/** Longest line description the claim can hold (OA.md §2.2). */
export const MAX_DESCRIPTION = 200

/** What to ask when a description is too long to be saved, else null.
 *  `prefix` is what the form stores in front of it (a TRV line's category).
 *  Counted in characters, like the server: an emoji is one (ISS-0404). */
export function descriptionTooLong(description: string, prefix = ''): string | null {
  if ([...`${prefix}${description}`.trim()].length <= MAX_DESCRIPTION) return null
  return `shorten the Description to ${MAX_DESCRIPTION - prefix.length} characters (it has ${[...description].length})`
}

/** "Line 2: select a Budget Account and enter the Net amount". `more` = asks
 *  that are not about an empty field. */
export function lineMessage(where: string, fields: (LineField | TripField)[], more: string[] = []): string {
  const asks = [...fields.map((f) => ASK[f]), ...more]
  const said = asks.length > 1 ? `${asks.slice(0, -1).join(', ')} and ${asks[asks.length - 1]}` : asks[0]
  return `${where}: ${said}`
}

/**
 * After a save refused for missing line fields, bring the first one into view
 * and focus it. The list of what is missing sits under the lines, below the
 * fold on a long claim or a phone, so on its own the refusal looked like a
 * Save button that did nothing (0193). Fields mark themselves with
 * aria-invalid="true"; only a rendered one counts, so the phone card is found
 * rather than the hidden desktop table row (ISS-0255). With none rendered (a
 * collapsed section), the message list is shown instead.
 *
 * Call the returned function on each refused save.
 */
export function useJumpToFirstInvalid(): () => void {
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (!attempt) return
    // Two frames: the red outlines render first, and a collapsed TRV section
    // opens itself in its own effect.
    let inner = 0
    const outer = requestAnimationFrame(() => {
      inner = requestAnimationFrame(() => {
        const shown = (el: Element) => el.getClientRects().length > 0
        const field = Array.from(document.querySelectorAll<HTMLElement>('[aria-invalid="true"]')).find(shown)
        const target = field ?? Array.from(document.querySelectorAll<HTMLElement>('[data-line-issues]')).find(shown)
        if (!target) return
        target.scrollIntoView({ block: 'center', behavior: 'smooth' })
        if (field) field.focus({ preventScroll: true })
      })
    })
    return () => { cancelAnimationFrame(outer); cancelAnimationFrame(inner) }
  }, [attempt])
  return useCallback(() => setAttempt((n) => n + 1), [])
}
