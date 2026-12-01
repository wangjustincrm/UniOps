import { useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Cluster, DetailList, PathCell, RefLink, Stack, Text, TreePicker, pathText, useCan, useNotices, type FoundNode } from '@/platform-ui'
import { readMoved } from '@/features/common/moved'
import { api } from '@/lib/api'
import { CUSTOMER_KINDS, PLACE_KINDS, customerGroupsTree, placesTree } from '@/features/trees/trees'
import type { OrderRead } from '../ordersApi'

type Picked = { id: number; text: string } | null

const pick = (n: FoundNode): Picked => ({ id: n.id, text: pathText(n.path) })

/** Where the order is filed (user 2026-12-01): its customer group and its place, set from the order itself or by a
 *  person (sales.order.operate) — a person's filing stays until it is given back ("File automatically again"); and its
 *  online buyer, a link to their page, for whom may read customers (the server sends `customer` to them only). */
export function FilingTab({ o }: { o: OrderRead & { customer?: { id: number } | null } }) {
  const qc = useQueryClient()
  const notices = useNotices()
  const [editing, setEditing] = useState(false)
  const [group, setGroup] = useState<Picked>(null)
  const [place, setPlace] = useState<Picked>(null)
  const operate = useCan('sales.order.operate')
  const send = async (path: string, body?: unknown) => {
    try {
      await api.post(`/orders/${o.id}/${path}?version=${o.version}`, body)
      setEditing(false)
      await readMoved(qc, o.id, { answered: true })
    } catch (e) {
      notices.notify({ tone: 'error', key: 'filing', text: e instanceof Error ? e.message : String(e) })
    }
  }
  const items: Parameters<typeof DetailList>[0]['items'] = [
    ['Customer group', <PathCell key="g" value={o.customer_group} max={6} />], ['Place', <PathCell key="p" value={o.place} max={6} />],
    ...(o.customer ? [['Customer', <RefLink key="c" record={{ type: 'sales.customer', key: o.customer.id }}>Open customer #{o.customer.id}</RefLink>] as [string, ReactNode]] : []),
  ]
  return (
    <Stack gap={3}>
      <DetailList items={items} />
      <Text tone="soft" size="xs">
        {o.classified_by === 'person' ? 'Set by a person: a change of the order does not move it.'
          : o.classified_by === 'auto' ? 'Filed from the order (its partner and ship-to), and kept up to date.' : 'Not filed yet.'}
      </Text>
      {operate && !editing && (
        <Cluster>
          <Button variant="secondary" onClick={() => { setGroup(null); setPlace(null); setEditing(true) }}>Change…</Button>
          {o.classified_by === 'person' && <Button variant="secondary" onClick={() => void send('filing/automatic')}>File automatically again</Button>}
        </Cluster>
      )}
      {operate && editing && (
        <Stack gap={2}>
          <Cluster>
            <Text tone="soft">Customer group</Text>
            <TreePicker client={customerGroupsTree} kinds={CUSTOMER_KINDS} label="Choose a customer group" onPick={(n) => setGroup(pick(n))}
              trigger={<Button variant="secondary">{group?.text ?? 'Choose…'}</Button>} />
          </Cluster>
          <Cluster>
            <Text tone="soft">Place</Text>
            <TreePicker client={placesTree} kinds={PLACE_KINDS} allowKinds={['province', 'city']} label="Choose a place" onPick={(n) => setPlace(pick(n))}
              trigger={<Button variant="secondary">{place?.text ?? 'Choose…'}</Button>} />
          </Cluster>
          <Cluster>
            <Button disabled={!group && !place} onClick={() => void send('filing', {
              customer_node_id: group?.id ?? o.customer_node_id ?? null, place_id: place?.id ?? o.place_id ?? null })}>Save</Button>
            <Button variant="ghost" onClick={() => setEditing(false)}>Cancel</Button>
          </Cluster>
        </Stack>
      )}
    </Stack>
  )
}
