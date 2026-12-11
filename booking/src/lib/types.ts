/**
 * TypeScript mirrors of booking-api Pydantic schemas.
 * Keep in sync with booking-api/app/schemas/*.py
 */

// ── Room ──────────────────────────────────────────────────────────────────────

/** status_now values returned by GET /api/v1/rooms and /api/v1/rooms/availability */
export type RoomStatusNow = 'free' | 'in_use' | 'starting_soon' | 'booked' | 'disabled' | 'maintenance'

/** Admin-level room status (availability of the physical room resource) */
export type RoomStatus = 'available' | 'disabled' | 'maintenance'

export interface RoomWithStatusOut {
  id: string
  name: string
  code: string
  campus: string | null
  building: string | null
  floor: string | null
  area: string | null
  capacity: number
  equipment: string[]
  room_type: string
  open_time_start: string | null  // "HH:MM:SS" local-time string
  open_time_end: string | null
  advance_booking_days: number | null
  status: RoomStatus
  owner_department: string | null
  notes: string | null
  image_file_ids: string[]
  created_at: string
  updated_at: string
  // real-time computed fields
  status_now: RoomStatusNow
  next_meeting_at: string | null
}

/** Room detail with today's and this week's bookings */
export interface RoomDetailOut extends RoomWithStatusOut {
  /** Opening hours that apply, "HH:MM": the room's own or the configured default. */
  hours_start: string
  hours_end: string
  today_bookings: BookingSlimOut[]
  week_bookings: BookingSlimOut[]
}

// ── Booking ───────────────────────────────────────────────────────────────────

export interface BookingSlimOut {
  id: string
  title: string
  starts_at: string
  ends_at: string
  organizer_name: string
}

export interface BookingOut extends BookingSlimOut {
  description: string | null
  attendee_ids: string[]
  room_id: string
  room_name: string
  room_code: string
  status: string
  series_id: string | null
  rrule: string | null
  sync_status: string
  ical_sequence: number
}

// ── Suggestions ───────────────────────────────────────────────────────────────

export interface SuggestOut {
  nearest_slots: { starts_at: string; ends_at: string }[]
  alternative_rooms: RoomWithStatusOut[]
}

// ── Series ────────────────────────────────────────────────────────────────────

export interface SeriesSpec {
  freq: 'daily' | 'weekly'
  interval: number
  count?: number | null
  until?: string | null
}

/** Request body for PATCH /bookings/series/{series_id}.
 *  start_time / end_time are "HH:MM" local-time strings (DISPLAY_TIMEZONE).
 *  Both must be provided together or both omitted.
 */
export interface SeriesUpdate {
  title?: string | null
  description?: string | null
  attendee_ids?: string[] | null
  room_id?: string | null
  start_time?: string | null   // "HH:MM"
  end_time?: string | null     // "HH:MM"
}

// ── Directory ─────────────────────────────────────────────────────────────────

export interface DirectoryUserOut {
  id: string
  full_name: string
  email: string
}

// ── Constants ─────────────────────────────────────────────────────────────────

export const EQUIPMENT_OPTIONS = [
  'tv',
  'projector',
  'whiteboard',
  'video_conf',
  'phone_conf',
] as const

export type EquipmentOption = (typeof EQUIPMENT_OPTIONS)[number]

export const EQUIPMENT_LABELS: Record<EquipmentOption, string> = {
  tv: 'TV',
  projector: 'Projector',
  whiteboard: 'Whiteboard',
  video_conf: 'Video Conference',
  phone_conf: 'Phone Conference',
}

export const ROOM_TYPES = [
  'standard',
  'training',
  'boardroom',
  'multi_function',
] as const

export type RoomType = (typeof ROOM_TYPES)[number]

export const ROOM_TYPE_LABELS: Record<RoomType, string> = {
  standard: 'Standard',
  training: 'Training Room',
  boardroom: 'Boardroom',
  multi_function: 'Multi-Function',
}

// ── Admin — Rooms ─────────────────────────────────────────────────────────────

/** RoomOut without real-time fields (admin CRUD responses) */
export interface RoomOut {
  id: string
  name: string
  code: string
  campus: string | null
  building: string | null
  floor: string | null
  area: string | null
  capacity: number
  equipment: string[]
  room_type: string
  open_time_start: string | null
  open_time_end: string | null
  advance_booking_days: number | null
  status: RoomStatus
  owner_department: string | null
  notes: string | null
  image_file_ids: string[]
  created_at: string
  updated_at: string
}

export interface RoomCreate {
  name: string
  code: string
  campus?: string | null
  building?: string | null
  floor?: string | null
  area?: string | null
  capacity: number
  equipment?: string[]
  room_type?: string
  open_time_start?: string | null
  open_time_end?: string | null
  advance_booking_days?: number | null
  owner_department?: string | null
  notes?: string | null
  image_file_ids?: string[]
}

export interface RoomUpdate {
  name?: string | null
  code?: string | null
  campus?: string | null
  building?: string | null
  floor?: string | null
  area?: string | null
  capacity?: number | null
  equipment?: string[] | null
  room_type?: string | null
  open_time_start?: string | null
  open_time_end?: string | null
  advance_booking_days?: number | null
  owner_department?: string | null
  notes?: string | null
  image_file_ids?: string[] | null
}

export interface StatusChangeOut {
  room: RoomOut
  affected_future_bookings: number
}

export interface ImportResult {
  created: number
  errors: Array<{ row: number; message: string }>
}

// ── Admin — Config ─────────────────────────────────────────────────────────────

export interface SmtpSettings {
  host: string | null
  port: number | null
  user: string | null
  password: string | null
  use_tls: boolean | null
  from_email: string | null
}

export interface BookingRules {
  slot_minutes: number | null
  min_duration_minutes: number | null
  max_duration_minutes: number | null
  advance_days: number | null
  default_open_start: string | null
  default_open_end: string | null
  notify_room_admin: boolean | null
  room_admin_emails: string[]
}

export interface AdminConfig {
  smtp_settings: SmtpSettings
  rules: BookingRules
  organizer_mode: 'system' | 'initiator'
}

// ── Admin — Bookings ──────────────────────────────────────────────────────────

export interface BookingAdminOut extends BookingOut {
  // organizer_name is already on BookingOut
}

export interface AdminBookingListOut {
  items: BookingAdminOut[]
  total: number
}

export interface AdminBookingFilters {
  room_id?: string
  organizer_id?: string
  date_from?: string
  date_to?: string
  status?: string
  /** Organizer name contains (case-insensitive) — filtered by the API. */
  organizer?: string
  limit?: number
  offset?: number
  /** Server sort (booking-api ?sort=&dir=). */
  sort?: string
  dir?: 'asc' | 'desc'
}

/** GET /bookings/mine/paged response. */
export interface MyBookingPageOut {
  items: BookingOut[]
  total: number
}

export interface MyBookingPageFilters {
  /** upcoming = confirmed and not yet ended; past = everything else. */
  scope?: 'upcoming' | 'past'
  sort?: string
  dir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

// ── Admin — Notifications ─────────────────────────────────────────────────────

export interface NotificationLogOut {
  id: string
  booking_id: string | null
  notif_type: string
  recipients: string[]
  status: string
  error: string | null
  retry_count: number
  sent_at: string | null
  created_at: string
}

export interface NotificationListOut {
  items: NotificationLogOut[]
  total: number
}

// ── Day Summary ───────────────────────────────────────────────────────────────

export interface DaySummaryRoom {
  id: string
  name: string
  code: string
  floor: string | null
  area: string | null
  capacity: number
  status: 'available' | 'maintenance'
}

/** BookingSlimOut extended with room_id for the day-summary grid. */
export interface DaySummaryBooking extends BookingSlimOut {
  room_id: string
}

export interface DaySummaryOut {
  date: string          // "YYYY-MM-DD"
  open_start: string    // "HH:MM" — first hour to show (covers every room and meeting)
  open_end: string      // "HH:MM" — last hour to show, up to "24:00"
  timezone: string      // IANA name, e.g. "America/Toronto"
  rooms: DaySummaryRoom[]
  bookings: DaySummaryBooking[]
}
