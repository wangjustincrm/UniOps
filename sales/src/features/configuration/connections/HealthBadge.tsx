import { Mark, Tooltip } from '@/platform-ui'
import { connectionHealth } from './connectionHealth'
import type { ConnectionRead } from './connectionsApi'

/** The connection's health as one badge; the tooltip says what to do. */
export function HealthBadge({ c }: { c: ConnectionRead }) {
  const h = connectionHealth(c)
  return <Tooltip tip={h.tip}><span><Mark of={null} tone={h.tone}>{h.label}</Mark></span></Tooltip>
}
