import { Building2, Globe, Map as MapIcon, MapPin, Radio, Store, Tag, Warehouse } from 'lucide-react'
import { createTreeClient, registerTree, type TreeKind } from '@/platform-ui'
import { api } from '@/lib/api'

// Sales' two trees (sales-api app/services/trees.py, design step 3 P2): their API clients, each kind's icon and name,
// and their registration as the trees the Orders list's fields are filed under (FieldMeta.tree).

export const customerGroupsTree = createTreeClient(api, '/trees/customer-groups')
export const placesTree = createTreeClient(api, '/trees/places')

const icon = (I: typeof Store) => <I aria-hidden className="h-3.5 w-3.5" />
export const CUSTOMER_KINDS: Record<string, TreeKind> = {
  channel: { icon: icon(Radio), label: 'Channel' },
  account: { icon: icon(Building2), label: 'Account' },
  banner: { icon: icon(Tag), label: 'Banner' },
  province: { icon: icon(MapIcon), label: 'Province' },
  city: { icon: icon(MapPin), label: 'City' },
  location: { icon: icon(Warehouse), label: 'Location' },
  store: { icon: icon(Store), label: 'Store' },
}
export const PLACE_KINDS: Record<string, TreeKind> = {
  country: { icon: icon(Globe), label: 'Country' },
  province: { icon: icon(MapIcon), label: 'Province' },
  city: { icon: icon(MapPin), label: 'City' },
}

registerTree('sales.customer_node', customerGroupsTree)
registerTree('sales.place', placesTree)
