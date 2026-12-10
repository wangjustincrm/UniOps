import { createResourceClient } from '@/platform-ui'
import { api } from '@/lib/api'

export interface DcRoutingRead {
  id: number
  partner_code: string
  ship_to_gln: string
  /** A location holds a DC number, an address, or both. */
  dc_number: string | null
  name: string | null
  address1: string | null
  address2: string | null
  city: string | null
  province: string | null
  zip: string | null
  country: string | null
  notes: string | null
  active: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
type Held = 'dc_number' | 'name' | 'address1' | 'address2' | 'city' | 'province' | 'zip' | 'country' | 'notes' | 'active'
export type DcRoutingCreate = Pick<DcRoutingRead, 'partner_code' | 'ship_to_gln' | Held>
export type DcRoutingUpdate = Pick<DcRoutingRead, Held>

export const DC_ROUTING_PATH = '/config/dc-routing'
export const dcRoutingClient = createResourceClient<DcRoutingRead, DcRoutingCreate, DcRoutingUpdate>(api, DC_ROUTING_PATH)
