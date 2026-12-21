import { create } from 'zustand'
import type { DirectoryUserOut, SeriesSpec } from '@/lib/types'

/** What is typed on the booking form of one room. */
export interface BookingDraft {
  title: string
  description: string
  date: string
  startTime: string
  endTime: string
  attendees: DirectoryUserOut[]
  needsVideoConf: boolean
  series: SeriesSpec | null
}

/**
 * The form on its way to another room's booking page, when a room under
 * "Alternative rooms" is picked (BK-SUG-04). Not router state: every page runs
 * in its own tab at `<Routes location={path}>`, where `location.state` is always
 * null, so the form arrived empty (ISS-0395). Used once, then dropped.
 */
interface CarriedDraft {
  carried: { roomId: string; draft: BookingDraft } | null
  carry: (roomId: string, draft: BookingDraft) => void
  drop: () => void
}

export const useCarriedDraft = create<CarriedDraft>()((set) => ({
  carried: null,
  carry: (roomId, draft) => set({ carried: { roomId, draft } }),
  drop: () => set({ carried: null }),
}))

/** The server's limit (BK-BOOK-01). */
const TITLE_MAX = 255

/** What must be put right before the booking can be sent, in words; null if
 *  nothing. The server refuses these with a message about field names. */
export function bookingFormProblem(title: string, series: SeriesSpec | null = null): string | null {
  const length = title.trim().length
  if (length > TITLE_MAX) {
    return `The title can have up to ${TITLE_MAX} characters. It has ${length} now.`
  }
  if (series && !series.count && !series.until) {
    return 'Choose the date on which the repeat ends, or end it after a number of occurrences.'
  }
  return null
}
