import { Text } from './Text'

/** The change from `base` to `current` in percent, e.g. "▲ 12.3% vs LY" (green up, red down; `invert` when down is
 *  good). `label` is the short comparison ("vs LY"), `title` the long one, read aloud ("last year"). Nothing to compare
 *  (no base, or both 0): "—"; from 0 to something: "new". */
export function DeltaBadge({ current, base, label, title, invert }: {
  current: number | null | undefined; base: number | null | undefined; label: string; title?: string; invert?: boolean
}) {
  const long = title ?? label
  let shown: string, read: string, tone: 'faint' | 'success' | 'danger' = 'faint'
  if (current == null || base == null || (base === 0 && current === 0)) {
    shown = '—'
    read = `no comparison with ${long}`
  } else if (base === 0) {
    shown = 'new'
    read = `new compared with ${long}`
  } else {
    const pct = ((current - base) / Math.abs(base)) * 100
    const size = `${Math.abs(pct).toFixed(1)}%`
    if (Math.abs(pct) < 0.05) {
      shown = size
      read = `flat compared with ${long}`
    } else {
      const up = pct > 0
      shown = `${up ? '▲' : '▼'} ${size}`
      read = `${up ? 'up' : 'down'} ${size} compared with ${long}`
      tone = up !== Boolean(invert) ? 'success' : 'danger'
    }
  }
  return (
    <Text size="xs" nums className="whitespace-nowrap">
      <span aria-hidden><Text weight="medium" tone={tone}>{shown}</Text> <Text tone="faint">{label}</Text></span>
      <span className="sr-only">{read}</span>
    </Text>
  )
}
