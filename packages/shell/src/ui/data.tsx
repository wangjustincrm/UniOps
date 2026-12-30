/** Figures and identifiers: Amount, DocNumber, Stat, DescriptionList, Tabs. */
import React from 'react'
import { ArrowRight } from 'lucide-react'
import { cn } from '../lib/cn'
import { formatMoney } from '../lib/money'
import { Skeleton } from './skeleton'

/**
 * A plain figure: 2 decimals, thousands separators, no currency.
 * Amount with a currency uses formatMoney (lib/money.ts).
 */
export function formatAmount(value: number | string | null | undefined, opts: { decimals?: number } = {}): string {
  if (value === null || value === undefined || value === '') return '—'
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n)) return String(value)
  const d = opts.decimals ?? 2
  return n.toLocaleString('en-CA', { minimumFractionDigits: d, maximumFractionDigits: d })
}

export function Amount({ value, currency, decimals, className, tone }: {
  value: number | string | null | undefined
  currency?: string | null
  decimals?: number
  className?: string
  /** Colour negatives red / positives green when the sign carries meaning. */
  tone?: 'auto' | 'none'
}) {
  const n = typeof value === 'number' ? value : Number(value)
  const color = tone === 'auto' && Number.isFinite(n) ? (n < 0 ? 'text-danger-fg' : n > 0 ? 'text-success-fg' : undefined) : undefined
  // With a currency: the money rule (ISS-0307), symbol before the number,
  // "CA$1,234.00" — no longer "1,234.00 CAD". Without one: the bare figure,
  // for columns whose header already names the currency.
  return (
    <span className={cn('whitespace-nowrap font-mono tabular-nums', color, className)}>
      {currency ? formatMoney(value, currency, { decimals }) : formatAmount(value, { decimals })}
    </span>
  )
}

/** The UniOps signature: document numbers (PO-…, PA-…, AP-…) in one mono style. */
export function DocNumber({ children, className, as: As = 'span', ...props }: {
  children: React.ReactNode; className?: string; as?: 'span' | 'code'
} & React.HTMLAttributes<HTMLElement>) {
  return (
    <As className={cn('whitespace-nowrap font-mono text-[0.92em] tracking-normal text-fg-secondary', className)} {...props}>
      {children}
    </As>
  )
}

const STAT_TONE = {
  neutral: 'text-fg',
  good: 'text-success-fg',
  bad: 'text-danger-fg',
  warning: 'text-warning-fg',
} as const

/** Stat card: label, big figure, optional change with what it compares to.
 *
 *  icon       small icon in front of the label (colour it on the icon).
 *  tone       colour of the figure (good / bad / warning).
 *  attention  warning frame: the figure needs someone (e.g. overdue visits).
 *  arrow      arrow in the top-right corner: the card opens a list. On by
 *             default when onClick is given; pass it when the card sits
 *             inside a link, so every card that can be clicked shows it.
 *  size="sm"  compact figure for panels and windows.
 *  loading    figure not in yet: a grey bar instead of a number, so the card
 *             never shows 0 before the server has said 0 (ISS-0455 C1). */
export function Stat({
  label, value, change, changeTone = 'neutral', hint, className, onClick, active,
  icon, tone = 'neutral', attention, arrow, size = 'md', loading,
}: {
  label: React.ReactNode
  value: React.ReactNode
  change?: React.ReactNode
  changeTone?: 'neutral' | 'good' | 'bad'
  hint?: React.ReactNode
  className?: string
  onClick?: () => void
  /** Selected as a filter. */
  active?: boolean
  icon?: React.ReactNode
  tone?: keyof typeof STAT_TONE
  attention?: boolean
  arrow?: boolean
  size?: 'md' | 'sm'
  loading?: boolean
}) {
  const Comp = onClick ? 'button' : 'div'
  const showArrow = arrow ?? !!onClick
  const sm = size === 'sm'
  return (
    <Comp
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      aria-pressed={onClick ? !!active : undefined}
      className={cn(
        'relative flex flex-col gap-1 border bg-surface text-left',
        sm ? 'rounded-lg px-3 py-2' : 'rounded-xl px-5 py-4',
        attention
          ? 'border-warning-line shadow-[inset_0_0_0_1px_var(--color-warning-line)]'
          : active ? 'border-accent shadow-[inset_0_0_0_1px_var(--color-accent)]' : 'border-line-subtle',
        showArrow && 'transition-colors hover:border-line-strong',
        className,
      )}
    >
      <span className={cn('flex items-center gap-1.5 font-medium text-fg-muted', sm ? 'text-xs' : 'text-sm', showArrow && 'pr-6')}>
        {icon && <span aria-hidden className="flex shrink-0">{icon}</span>}
        {label}
      </span>
      {showArrow && <ArrowRight aria-hidden className={cn('absolute h-4 w-4 text-fg-faint', sm ? 'right-3 top-2' : 'right-5 top-4')} />}
      {loading
        ? <span role="status" aria-label="Loading" className={cn('flex items-center', sm ? 'h-5' : 'h-8')}><Skeleton className={sm ? 'w-10' : 'w-16'} /></span>
        : <span className={cn('font-mono tabular-nums', sm ? 'text-sm font-semibold' : 'text-2xl font-medium', STAT_TONE[tone])}>{value}</span>}
      {change && (
        <span className={cn('text-xs', changeTone === 'good' ? 'text-success-fg' : changeTone === 'bad' ? 'text-danger-fg' : 'text-fg-muted')}>{change}</span>
      )}
      {hint && <span className="text-xs text-fg-muted">{hint}</span>}
    </Comp>
  )
}

/** Label/value pairs on detail pages. */
export function DescriptionList({ items, columns = 2, className }: {
  items: Array<{ label: React.ReactNode; value: React.ReactNode; span?: 1 | 2 | 3 | 4; key?: string }>
  columns?: 1 | 2 | 3 | 4
  className?: string
}) {
  const cols = { 1: 'sm:grid-cols-1', 2: 'sm:grid-cols-2', 3: 'sm:grid-cols-3', 4: 'sm:grid-cols-4' }[columns]
  const span = { 1: '', 2: 'sm:col-span-2', 3: 'sm:col-span-3', 4: 'sm:col-span-4' }
  return (
    <dl className={cn('grid grid-cols-1 gap-x-6 gap-y-4', cols, className)}>
      {items.map((it, i) => (
        <div key={it.key ?? i} className={cn('min-w-0', it.span && span[it.span])}>
          <dt className="text-xs font-medium text-fg-muted">{it.label}</dt>
          <dd className="mt-1 break-words text-sm text-fg">{it.value ?? '—'}</dd>
        </div>
      ))}
    </dl>
  )
}

export interface TabItem<K extends string = string> {
  key: K; label: React.ReactNode; count?: number; disabled?: boolean
  /** danger: the count needs attention (exceptions, overdue). */
  countTone?: 'muted' | 'danger'
}

/** The look of an underline tab row and of one tab. <Tabs> uses it; a row of
 *  links (Portal Staff, where each tab is its own page) uses it directly.
 *  The rule under the row is an inset shadow, not a border: with a border the
 *  selected tab had to reach 1px below the row to cover it, that 1px was cut
 *  off, and at some zoom levels nothing of the line was left (ISS-0443). */
export const tabRowClass = 'flex gap-1 overflow-x-auto overflow-y-hidden shadow-[inset_0_-1px_0_var(--color-line)]'
export function tabClass(on: boolean) {
  return cn(
    'inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2.5 text-sm transition-colors disabled:opacity-40',
    on ? 'border-accent font-medium text-fg' : 'border-transparent text-fg-muted hover:text-fg',
  )
}

/** Underline tabs for switching views on one page. */
// K is inferred from `value` only (items are NoInfer): otherwise an items array
// built with .map() widens K to string and a typed setState no longer fits onChange.
export function Tabs<K extends string>({ items, value, onChange, className }: {
  items: TabItem<NoInfer<K>>[]; value: K; onChange: (k: NoInfer<K>) => void; className?: string
}) {
  // overflow-y-hidden: overflow-x-auto alone makes overflow-y auto too, and a
  // rounding pixel would show a tiny vertical scrollbar (ISS-0305).
  return (
    <div role="tablist" className={cn(tabRowClass, className)}>
      {items.map((t) => {
        const on = t.key === value
        return (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={on}
            disabled={t.disabled}
            onClick={() => onChange(t.key)}
            className={tabClass(on)}
          >
            {t.label}
            {t.count !== undefined && (
              <span className={cn('font-mono text-xs tabular-nums', t.countTone === 'danger' ? 'rounded bg-danger-soft px-1 text-danger-fg' : 'text-fg-muted')}>
                {t.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}

/** Pill-free segmented control for 2–4 options (filters, modes). */
export function Segmented<K extends string>({ items, value, onChange, className, size = 'sm' }: {
  items: Array<{ key: NoInfer<K>; label: React.ReactNode }>; value: K; onChange: (k: NoInfer<K>) => void; className?: string; size?: 'sm' | 'md'
}) {
  return (
    <div role="radiogroup" className={cn('inline-flex rounded-lg border border-line bg-surface-subtle p-0.5', className)}>
      {items.map((it) => {
        const on = it.key === value
        return (
          <button
            key={it.key}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => onChange(it.key)}
            className={cn(
              'rounded-md px-3 font-medium transition-colors',
              size === 'sm' ? 'h-7 text-xs' : 'h-8 text-sm',
              on ? 'bg-surface text-fg shadow-xs' : 'text-fg-muted hover:text-fg',
            )}
          >
            {it.label}
          </button>
        )
      })}
    </div>
  )
}

/** Single-select filter chips that wrap (status filters, date presets). */
export function ChipGroup<K extends string>({ items, value, onChange, className, label }: {
  items: Array<{ key: NoInfer<K>; label: React.ReactNode; count?: number }>
  value: K
  onChange: (k: NoInfer<K>) => void
  className?: string
  /** Accessible name for the group, e.g. "Status". */
  label?: string
}) {
  return (
    <div role="radiogroup" aria-label={label} className={cn('flex flex-wrap gap-1.5', className)}>
      {items.map((it) => {
        const on = it.key === value
        return (
          <button
            key={it.key}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => onChange(it.key)}
            className={cn(
              'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors',
              on ? 'border-accent bg-accent-soft text-accent-fg' : 'border-line bg-surface text-fg-secondary hover:border-line-strong hover:text-fg',
            )}
          >
            {it.label}
            {it.count !== undefined && <span className="font-mono tabular-nums text-fg-muted">{it.count}</span>}
          </button>
        )
      })}
    </div>
  )
}

/** One on/off filter chip (e.g. "Overdue" next to a status ChipGroup). */
export function Chip({ pressed, tone = 'accent', onClick, className, children }: {
  pressed: boolean
  tone?: 'accent' | 'danger'
  onClick: () => void
  className?: string
  children: React.ReactNode
}) {
  const on = tone === 'danger' ? 'border-danger-line bg-danger-soft text-danger-fg' : 'border-accent bg-accent-soft text-accent-fg'
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'inline-flex h-7 items-center gap-1.5 rounded-md border px-2.5 text-xs font-medium transition-colors',
        pressed ? on : 'border-line bg-surface text-fg-secondary hover:border-line-strong hover:text-fg',
        className,
      )}
    >
      {children}
    </button>
  )
}
