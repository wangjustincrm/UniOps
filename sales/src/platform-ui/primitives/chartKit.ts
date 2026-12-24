import { useCallback, useRef, useState, type KeyboardEvent } from 'react'

// What the SVG charts share (StackedBarChart, LineChart): the series colours, the axis scale, short numbers and the
// keyboard focus that moves along the marks. No business words here: a chart is configured by its props.

/** The categorical slots, in a fixed order (validated light-mode palette): a series keeps its slot by its place in the
 *  series list the page gives, never by its rank in the data shown. A ninth series is folded into "Other" by the page. */
export const CHART_COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'] as const
export const chartColor = (i: number) => CHART_COLORS[i % CHART_COLORS.length]

/** A round top for an axis and its ticks (about four steps of 1, 2, 2.5 or 5 × 10ⁿ). */
export function niceScale(max: number, steps = 4): { top: number; ticks: number[] } {
  if (!(max > 0)) return { top: 1, ticks: [0] }
  const raw = max / steps
  const p = 10 ** Math.floor(Math.log10(raw))
  const step = ([1, 2, 2.5, 5, 10].find((m) => m * p >= raw) ?? 10) * p
  const top = step * Math.ceil(max / step)
  const ticks: number[] = []
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(Number(v.toPrecision(12)))
  return { top, ticks }
}

/** A short number for an axis: 950, 12K, 1.2M. */
export function compactNumber(n: number): string {
  const a = Math.abs(n)
  const short = (v: number, s: string) => `${Number(v.toFixed(v < 10 ? 1 : 0))}${s}`
  if (a >= 1e9) return short(n / 1e9, 'B')
  if (a >= 1e6) return short(n / 1e6, 'M')
  if (a >= 1e3) return short(n / 1e3, 'K')
  return String(Number(n.toFixed(a < 10 ? 1 : 0)))
}

/** Which marks get an axis label: every k-th, so that labels sit at least `minGap` px apart, and the last one (the
 *  k-th before it then gives way). */
export function labelEvery(band: number, minGap = 56): number {
  return Math.max(1, Math.ceil(minGap / Math.max(band, 1)))
}
export function showsTick(i: number, count: number, every: number): boolean {
  return i === count - 1 || (i % every === 0 && count - 1 - i >= every)
}

/** One tab stop for a row of marks (roving focus): ←/→ move, Home/End jump, Enter/Space open. `active` is the mark
 *  shown (hovered or focused), for the tooltip. */
export function useMarkFocus(count: number, onOpen?: (i: number) => void) {
  const [active, setActive] = useState<number | null>(null)
  const [stop, setStop] = useState(0)
  const refs = useRef<(SVGElement | null)[]>([])
  const focus = useCallback((i: number) => {
    const n = Math.max(0, Math.min(count - 1, i))
    setStop(n)
    setActive(n)
    refs.current[n]?.focus()
  }, [count])
  const onKeyDown = (i: number) => (e: KeyboardEvent) => {
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: count - 1 }[e.key]
    if (to !== undefined) { e.preventDefault(); focus(to) } else if ((e.key === 'Enter' || e.key === ' ') && onOpen) { e.preventDefault(); onOpen(i) }
  }
  const markProps = (i: number) => ({
    ref: (el: SVGElement | null) => { refs.current[i] = el },
    tabIndex: i === Math.min(stop, count - 1) ? 0 : -1,
    onKeyDown: onKeyDown(i),
    onFocus: () => { setStop(i); setActive(i) },
    onBlur: () => setActive(null),
    onMouseEnter: () => setActive(i),
    onMouseLeave: () => setActive(null),
  })
  return { active, markProps }
}
