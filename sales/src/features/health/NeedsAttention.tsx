import { NEEDS_REVIEW } from '@/app/oldAddresses'
import {
  Button, Cluster, Columns, Hint, QueryState, Section, Skeleton, StatCard, Text, useCan, useGoTo, useLookup, useOpenView, useRefresh,
} from '@/platform-ui'
import { OPERATIONS_READ } from '@/hooks/usePermissions'
import { fetchEvents } from '@/features/configuration/notifications/notificationsApi'
import { fetchDashboard, fetchHealth } from './healthApi'
import { HealthBadge } from './HealthBadge'
import { useOpenList } from './openList'

/** Home's "Needs attention" (FR-OB-52 / 52b): the order cards (each opens its list), what needs a person and the
 *  health. Every number is the total of the list it opens. The last runs are on the Health page. The health and the
 *  Failed files card are the technical pages' (user 2026-12-23): without sales.operations.read neither is shown nor
 *  asked for (the server leaves the card out too). */
export function NeedsAttention() {
  const goTo = useGoTo()
  const ops = useCan(OPERATIONS_READ)
  const dash = useLookup(['sales', 'dashboard'], fetchDashboard, { refetchInterval: 60_000, errors: 'inline' })
  const health = useLookup(ops ? ['sales', 'health'] : null, fetchHealth, { refetchInterval: 60_000 })
  useRefresh(dash, { queryKey: ['sales', 'dashboard'], compare: () => ({ text: null }) })
  const events = useLookup(['sales', 'notification-events'], fetchEvents, { staleTime: 300_000 })
  const label = (type: string) => events.data?.find((e) => `sales_${e.key}` === type)?.label
    ?? (type === 'sales_test' ? 'Test notification' : type)
  const openList = useOpenList()
  const openView = useOpenView()
  const h = health.data

  return (
    <Section title="Needs attention" level={2}
      actions={ops ? (
        <Cluster as="section" gap={2} align="center" size="sm" aria-label="Health">
          {h ? <><HealthBadge result={h.result} /><span>{h.cards.critical ?? 0} critical, {h.cards.warnings ?? 0} warnings</span></>
            : <Skeleton className="h-5 w-40" />}
          <Button size="sm" variant="ghost" onClick={() => goTo('/health')}>Open the health page</Button>
        </Cluster>
      ) : undefined}>
      <QueryState q={dash} skeleton="h-24">
        {(d) => (
          <>
            <Columns as="section" aria-label="Orders" cols={2} md={5}>
              {d.cards.filter((c) => ops || c.key !== 'failed_files').map((c) => (
                <StatCard key={c.key} compact label={c.label} count={c.count} tone={c.key === 'failed_files' && c.count ? 'danger' : 'neutral'}
                  onOpen={() => openList(c.link, c.label)}>
                  {c.parts.length > 0 && <Hint>{c.parts.map((p) => `${p.label} ${p.count}`).join(' · ')}</Hint>}
                </StatCard>
              ))}
            </Columns>
            <Columns as="section" aria-label="Needs a person" cols={2} md={4}>
              <StatCard compact label="Orders in review" count={d.needs_review} tone={d.needs_review ? 'warning' : 'neutral'}
                onOpen={() => { openView('/orders', 'orders', NEEDS_REVIEW) }} />
              <StatCard compact label="Waiting for delivery confirmation" count={d.waiting_delivery} onOpen={() => goTo('/deliveries')} />
              {d.open_tasks.map((t) => (
                <StatCard key={t.type} compact label={label(t.type)} count={t.count} tone="warning">
                  <Text tone="soft" size="xs">open in the Task Inbox</Text>
                </StatCard>
              ))}
              {d.open_tasks.length === 0 && <StatCard compact label="Open Sales tasks" count={0} />}
            </Columns>
          </>
        )}
      </QueryState>
    </Section>
  )
}
