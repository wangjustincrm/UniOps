import { api, fetchAllPages } from '@/lib/api'

export type GrStatus =
  | 'pending_ack'
  | 'collection_pending'
  | 'collected'
  | 'confirmed'
  | 'discrepancy'
  | 'rejected'
  | 'cancelled'

export type GrAction = 'acknowledge' | 'collect' | 'confirm' | 'reject' | 'discrepancy' | 'cancel' | 'resolve_damage'

export type GrDamageResolution = 'return' | 'credit'

export type GrLineCondition = 'good' | 'discrepancy' | 'damaged'

export interface ApiGrLineItem {
  id: string
  po_line_id: string
  description: string
  material_id?: string
  qty_ordered: number
  qty_received: number
  unit: string
  unit_price: number
  line_total: number
  condition: GrLineCondition
  discrepancy_notes?: string
  actual_qty?: number
}

export interface ApiGr {
  id: string
  number: string
  title: string
  gr_type: 'physical' | 'service'
  status: GrStatus
  currency: string
  po_id: string
  po_number: string
  vendor_id: string
  vendor_name: string
  storage_location?: string
  line_items: ApiGrLineItem[]
  received_by: string
  received_at: string
  notes?: string
  acknowledged_at?: string
  acknowledged_by?: string
  collected_at?: string
  collected_by?: string
  collection_notes?: string
  over_receipt_reason?: string | null
  damage_resolution?: GrDamageResolution | null
  damage_resolution_ref?: string | null
  damage_resolution_note?: string | null
  damage_resolved_at?: string | null
  damage_resolved_by?: string | null
  created_by?: string
  created_at: string
}

/** Per PO line: ordered, received, pending in GRs not yet collected, still open. */
export interface PoLineOpenQty {
  po_line_id: string
  ordered: number
  received: number
  pending: number
  open: number
}

/** A PO a receipt can be recorded for by the current user (GET /gr/receivable-pos,
 *  ISS-0358). Not an ApiPo: its readers may not hold View PO, so it carries only
 *  what New GR shows. */
export interface ReceivablePo {
  id: string
  number: string
  title: string
  type: number
  status: string
  currency: string
  total: number
  vendor_name: string
  expected_delivery?: string | null
}

export interface ReceivablePoDetail extends ReceivablePo {
  delivery_address?: string | null
  line_items: {
    id: string
    description: string
    material_id?: string
    qty: number
    received_qty: number
    unit: string
    unit_price: number
  }[]
}

/** The API refuses an over-receipt without a reason with a 422 whose detail starts with this. */
export const OVER_RECEIPT_PREFIX = 'Over-receipt'

export function isOverReceiptError(err: unknown): boolean {
  return err instanceof Error && err.message.startsWith(OVER_RECEIPT_PREFIX)
}

export interface GrAttachmentIn {
  filename: string
  content_type: string
  data: string  // base64
}

export interface CreateGrBody {
  title: string
  // NOTE: gr_type and vendor_id are NOT sent — the backend derives both from the
  // linked PO. line_total is likewise omitted (recomputed as qty × unit_price).
  currency: string
  po_id: string
  storage_location?: string
  received_by?: string
  line_items: Omit<ApiGrLineItem, 'id' | 'line_total'>[]
  notes?: string
  attachments?: GrAttachmentIn[]
  over_receipt_reason?: string
}

export interface GrActionBody {
  action: GrAction
  acknowledged_by?: string
  collected_by?: string
  comment?: string
  collection_notes?: string
  over_receipt_reason?: string
  damage_resolution?: GrDamageResolution
  damage_resolution_ref?: string
  damage_resolution_note?: string
}

export interface GrFilters {
  // Server-side column sort (GET … ?sort=<key>&dir=asc|desc); omitted = API default order.
  sort?: string
  dir?: 'asc' | 'desc'
  status?: GrStatus
  gr_type?: 'physical' | 'service'
  po_id?: string
  vendor_id?: string
  search?: string
  page?: number
  page_size?: number
}

export interface GrListResponse {
  items: ApiGr[]
  total: number
}

export const grService = {
  list: (filters?: GrFilters) =>
    api.get<GrListResponse>('/gr', filters),

  listAll: (filters?: Omit<GrFilters, 'page' | 'page_size'>): Promise<GrListResponse> =>
    fetchAllPages((page, page_size) => grService.list({ ...filters, page, page_size })),

  get: (id: string) =>
    api.get<ApiGr>(`/gr/${id}`),

  create: (body: CreateGrBody) =>
    api.post<ApiGr>('/gr', body),

  action: (id: string, body: GrActionBody) =>
    api.post<ApiGr>(`/gr/${id}/action`, body),

  openQuantities: (poId: string) =>
    api.get<PoLineOpenQty[]>('/gr/open-quantities', { po_id: poId }),

  receivablePos: () =>
    api.get<ReceivablePo[]>('/gr/receivable-pos'),

  receivablePo: (poId: string) =>
    api.get<ReceivablePoDetail>(`/gr/receivable-pos/${poId}`),
}
