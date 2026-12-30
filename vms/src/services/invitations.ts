/** Invitations — the Host's side (vms-api /invitations, logged in). */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { formatDate } from '@/lib/utils'
import { isRecordId, type AccessArea, type Page, type VisitorType, type VisitPurpose } from '@/services/api'

export type InvitationStatus = 'open' | 'closed' | 'cancelled'
export type EntryStatus = 'submitted' | 'confirmed' | 'removed'

export const ENTRY_STATUS_LABEL: Record<EntryStatus, string> = {
  submitted: 'Waiting for review', confirmed: 'Confirmed', removed: 'Removed',
}

export interface InvitationEntry {
  id: string
  first_name: string
  last_name: string
  company_name: string
  job_title: string | null
  phone: string | null
  email: string | null
  visitor_type: VisitorType
  visit_date: string
  health_answers: { version?: number; answers?: Record<string, string> } | null
  is_late: boolean
  status: EntryStatus
  /** Confirmed rows: the visit the row became. */
  visit_id?: string | null
  removed_reason?: string | null
  created_at: string
  updated_at: string
}

export interface Invitation {
  id: string
  host_id: string
  created_by: string
  company_or_event: string
  visit_purpose: VisitPurpose
  access_area: AccessArea
  start_date: string
  end_date: string
  /** Plant wall clock, "HH:MM:SS". */
  arrival_time: string
  departure_time: string | null
  contact_name: string
  contact_email: string
  message: string | null
  expected_visitors: number
  ppe_needed: boolean
  ppe_notes: string | null
  status: InvitationStatus
  list_confirmed_at: string | null
  token_expires_at: string
  link_sent_at: string | null
  created_at: string
  updated_at: string
  host_name: string | null
  entry_count: number
  entries?: InvitationEntry[] | null
  can_manage?: boolean | null
  /** Detail only, while open: the registration link (the QR code encodes the same). */
  registration_url?: string | null
  email_sent?: boolean | null
  /** Cancel only: visits cancelled with it, and visits left because the visitor had already arrived. */
  visits_cancelled?: number | null
  visits_left?: number | null
}

export interface CreateInvitationPayload {
  host_id?: string | null
  company_or_event: string
  visit_purpose: VisitPurpose
  access_area: AccessArea
  start_date: string
  end_date: string
  arrival_time: string
  departure_time?: string | null
  contact_name: string
  contact_email: string
  message?: string | null
  expected_visitors: number
  ppe_needed: boolean
  ppe_notes?: string | null
}

export const INVITATION_STATUS_LABEL: Record<InvitationStatus, string> = {
  open: 'Open', closed: 'Closed', cancelled: 'Cancelled',
}

export interface InvitationListFilters {
  status?: InvitationStatus
  page?: number
  page_size?: number
  sort?: string
  dir?: 'asc' | 'desc'
}

export function useInvitations(filters: InvitationListFilters = {}) {
  return useQuery<Page<Invitation>>({
    queryKey: ['vms-invitations', filters],
    queryFn: () => {
      const qs = new URLSearchParams()
      for (const [k, v] of Object.entries(filters)) {
        if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
      }
      return api.get<Page<Invitation>>(`/api/v1/invitations?${qs.toString()}`)
    },
    staleTime: 15_000,
  })
}

export function useInvitation(id: string | undefined) {
  return useQuery<Invitation>({
    queryKey: ['vms-invitation', id],
    queryFn: () => api.get<Invitation>(`/api/v1/invitations/${id}`),
    enabled: isRecordId(id),
  })
}

export function useCreateInvitation() {
  const qc = useQueryClient()
  return useMutation<Invitation, Error, CreateInvitationPayload>({
    mutationFn: (payload) => api.post<Invitation>('/api/v1/invitations', payload),
    onSuccess: (inv) => {
      qc.setQueryData(['vms-invitation', inv.id], inv)
      qc.invalidateQueries({ queryKey: ['vms-invitations'] })
    },
  })
}

/** cancel / regenerate-link / resend. */
export function useInvitationAction(id: string | undefined, action: 'cancel' | 'regenerate-link' | 'resend') {
  const qc = useQueryClient()
  return useMutation<Invitation, Error, void>({
    mutationFn: () => api.post<Invitation>(`/api/v1/invitations/${id}/${action}`, {}),
    onSuccess: (inv) => {
      qc.setQueryData(['vms-invitation', inv.id], inv)
      qc.invalidateQueries({ queryKey: ['vms-invitations'] })
    },
  })
}

function useInvitationMutation<V>(path: (v: V) => string, body: (v: V) => unknown) {
  const qc = useQueryClient()
  return useMutation<Invitation, Error, V>({
    mutationFn: (v) => api.post<Invitation>(path(v), body(v)),
    onSuccess: (inv) => {
      qc.setQueryData(['vms-invitation', inv.id], inv)
      qc.invalidateQueries({ queryKey: ['vms-invitations'] })
      // Confirm / remove make or cancel visits.
      qc.invalidateQueries({ queryKey: ['vms-visits'] })
      qc.invalidateQueries({ queryKey: ['vms-visit'] })
    },
  })
}

/** Confirm every row still waiting: each becomes a confirmed visit. */
export function useConfirmInvitationList(id: string | undefined) {
  return useInvitationMutation<void>(() => `/api/v1/invitations/${id}/confirm`, () => ({}))
}

/** Confirm one row (e.g. a late visitor). */
export function useConfirmInvitationEntry(id: string | undefined) {
  return useInvitationMutation<string>((entryId) => `/api/v1/invitations/${id}/entries/${entryId}/confirm`, () => ({}))
}

/** Remove a row; a confirmed row's visit is cancelled. */
export function useRemoveInvitationEntry(id: string | undefined) {
  return useInvitationMutation<{ entryId: string; reason?: string }>(
    ({ entryId }) => `/api/v1/invitations/${id}/entries/${entryId}/remove`,
    ({ reason }) => ({ reason: reason?.trim() || null }),
  )
}

/** Email the contact a note asking them to fix the list. */
export function useSendBackInvitation(id: string | undefined) {
  return useInvitationMutation<string>(() => `/api/v1/invitations/${id}/send-back`, (note) => ({ note }))
}

/** "2027-JAN-04" or "2027-JAN-04 – 2027-JAN-08" (bare dates, never shifted). */
export function dateRange(inv: { start_date: string; end_date: string }): string {
  return inv.start_date === inv.end_date
    ? formatDate(inv.start_date)
    : `${formatDate(inv.start_date)} – ${formatDate(inv.end_date)}`
}
