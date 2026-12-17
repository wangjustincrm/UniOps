import { createResourceClient } from '@/platform-ui'
import { api } from '@/lib/api'

export interface PartnerCodeRead {
  id: number
  partner_code: string
  buyer_part: string
  item_code: string
  /** The unit this code is sold in (Amazon's case-of-6 listing: CASE); null: the order line's own unit. */
  unit: string | null
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
export type PartnerCodeCreate = Pick<PartnerCodeRead, 'partner_code' | 'buyer_part' | 'item_code' | 'unit'>
export type PartnerCodeUpdate = Pick<PartnerCodeRead, 'item_code' | 'unit'>

export const PARTNER_CODES_PATH = '/config/partner-codes'
export const partnerCodesClient = createResourceClient<PartnerCodeRead, PartnerCodeCreate, PartnerCodeUpdate>(api, PARTNER_CODES_PATH)
