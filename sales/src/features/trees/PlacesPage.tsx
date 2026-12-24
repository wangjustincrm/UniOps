import { TreePage, useCan } from '@/platform-ui'
import { PLACE_KINDS, placesTree } from './trees'

/** Where the orders go (user 2026-12-01): Canada → province → city. */
export default function PlacesPage() {
  const canWrite = useCan('sales.config')
  return <TreePage title="Places" client={placesTree} kinds={PLACE_KINDS} canWrite={canWrite} autoCreatedNote="Made by the orders' filing — to review" />
}
