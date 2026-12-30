import { cn } from '../lib/cn'
import { PATH_SEP, shortPath } from './pathParts'

/** A path of names in a cell ("Retail EDI › Loblaws › … › Pickering › DC"), shortened in the middle; the whole path
 *  in its title. `value`: the server's text (parts joined by " › ") or the parts themselves. */
export function PathCell({ value, max = 4, className }: { value: string | (string | null)[] | null | undefined; max?: number; className?: string }) {
  if (value == null || (Array.isArray(value) ? value.length === 0 : value === '')) return null  // not filed: an empty cell
  const parts = Array.isArray(value) ? value : value.split(PATH_SEP)
  const whole = parts.map((p) => p ?? '…').join(PATH_SEP)
  const shown = shortPath(parts, max)
  return (
    <span title={whole} className={cn('inline-flex min-w-0 max-w-full items-center gap-1 whitespace-nowrap', className)}>
      {shown.map((p, i) => (
        <span key={i} className="inline-flex min-w-0 items-center gap-1">
          {i > 0 && <span aria-hidden className="text-neutral-400">›</span>}
          <span className={cn(i === shown.length - 1 ? 'truncate font-medium text-neutral-800' : 'truncate text-neutral-600')}>{p}</span>
        </span>
      ))}
    </span>
  )
}
