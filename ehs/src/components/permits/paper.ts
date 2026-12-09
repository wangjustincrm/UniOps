/**
 * HSE's paper permits on screen (round 20): the confined space entry permit
 * HSE-CS001 and the group LOTO permit ENG-F600.01 with its authorized worker
 * sign on/off sheet ENG-F601.01.
 *
 * The paper's boxes — their order and their wording — come from the server
 * (`/permit-forms`), so the screen, the printout and the rules the server
 * enforces read from one list.
 */
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'

export const FORM_CS = 'HSE-CS001'
export const FORM_LOTO = 'ENG-F600.01'

export interface Item { key: string; label: string }
export interface Role {
  key: string; label: string; min?: number; max?: number | null; certs: string[]
  /** ★ Round 21: a contractor may be named in this role (workers, rescuers). */
  contractor?: boolean
  /** ★ Round 21: replaced while the permit runs (the rescue team). */
  replaceable?: boolean
}

export interface PaperLists {
  cs: {
    ventilation: Item[]; gas_places: Item[]; training_checks: Item[]
    risk_items: Item[]; hazards: Item[]; ppe: Item[]
    rescue_method: Item[]; attendant_requirement: Item[]
    entrant_comm: Item[]; entry_watch: Item[]; backup_comm: Item[]
    /** In HSE's sign-off order, the pre-entry gas tester among them. */
    roles: Role[]; gas_tester_certs: string[]
    /** ★ Round 22: `no_ok` — a No is accepted (questions 2 and 3; the space may stay open). */
    closing_checks: (Item & { no_ok?: boolean })[]
  }
  loto: { roles: Role[] }
}

export interface Cert {
  key: string; label: string; valid: boolean
  found_as: string | null; expires_on: string | null
}

/** What the CS supervisor confirmed about a contractor's training (round 21). */
export interface ContractorTraining {
  seen_by: string | null; seen_by_id: string; at: string; certs: string[]; note: string
}

export interface RosterLine {
  id: string; capacity: string; user_id: string | null; person_name: string
  signature: string | null; signed_at: string; recorded_by_name: string | null
  certs: Cert[]
  external_company?: string | null
  contractor_training?: ContractorTraining | null
  /** ★ Round 21: a rescuer who left the permit, and the line that replaced one. */
  replaced_at?: string | null
  replaces_id?: string | null
}

/** The people on the permit now — not a rescuer who has been replaced. */
export function onPermit(roster: RosterLine[]): RosterLine[] {
  return roster.filter((r) => !r.replaced_at)
}

export interface Entry {
  id: string; user_id: string | null; person_name: string; lock_applied: boolean
  time_in: string; time_out: string | null
  recorded_by_name: string | null; out_recorded_by_name: string | null
}

export interface LotoPoint {
  id: string; seq: number; device: string; isolation_position: string | null
  lock_no: string | null
  completed_initials: string | null; completed_at: string | null; completed_by_name: string | null
  /** ★ Round 22: who completed it may not verify it. */
  completed_by_id?: string | null
  verified_initials: string | null; verified_at: string | null; verified_by_name: string | null
  removed_initials: string | null; removed_at: string | null; removed_by_name: string | null
}

export interface LotoWorker {
  id: string; user_id: string | null; person_name: string
  sign_on_signature: string; signed_on_at: string; lock_no: string | null
  verified_initials: string; sign_off_signature: string | null; signed_off_at: string | null
  recorded_by_name: string | null
}

export interface PermitLink { id: string; permit_no: string; status: string }

export interface PaperView {
  form: string | null
  roster: RosterLine[]
  entries: Entry[]
  points: LotoPoint[]
  workers: LotoWorker[]
  master: PermitLink | null
  continuations: PermitLink[]
}

/** The paper-form parts of a permit, as the permit page reads them. */
export interface PaperPermit {
  id: string; permit_no: string; status: string
  requested_by: string | null
  valid_from: string | null; valid_to: string | null
  issued_at: string | null; issued_by_name: string | null
  location_path: string | null; work_description: string
  details: Record<string, unknown>
  master_permit_id?: string | null
  inside_now?: string[]
  signed_on?: number | null
  loto_valid?: boolean | null
  blockers: string[]
}

export function formOf(permit: { details?: Record<string, unknown> }): string | null {
  const form = permit.details?.form
  return typeof form === 'string' ? form : null
}

export function usePaperLists() {
  return useQuery({
    queryKey: ['permit-forms'],
    queryFn: () => api.get<PaperLists>('/api/v1/permit-forms'),
    staleTime: 30 * 60_000,
  })
}

export function usePaper(permitId: string) {
  return useQuery({
    queryKey: ['permit-paper', permitId],
    queryFn: () => api.get<PaperView>(`/api/v1/permits/${permitId}/paper`),
    // The entrants log is read by whoever is standing at the space.
    refetchInterval: 30_000,
  })
}

/** Everything on the permit that a paper-form change can move. */
export function usePaperRefresh(permitId: string) {
  const queryClient = useQueryClient()
  return () => {
    queryClient.invalidateQueries({ queryKey: ['permits'] })
    queryClient.invalidateQueries({ queryKey: ['permit-paper', permitId] })
    queryClient.invalidateQueries({ queryKey: ['permit-gas', permitId] })
    queryClient.invalidateQueries({ queryKey: ['permit-signatures', permitId] })
  }
}

export const YES_NA: Item[] = [{ key: 'yes', label: 'Yes' }, { key: 'na', label: 'N/A' }]
export const YES_NO_NA: Item[] = [
  { key: 'yes', label: 'Yes' }, { key: 'no', label: 'No' }, { key: 'na', label: 'N/A' },
]

export function str(v: unknown): string { return typeof v === 'string' ? v : '' }
export function list(v: unknown): string[] { return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [] }
export function rec(v: unknown): Record<string, string | boolean> {
  return v && typeof v === 'object' && !Array.isArray(v) ? v as Record<string, string | boolean> : {}
}
