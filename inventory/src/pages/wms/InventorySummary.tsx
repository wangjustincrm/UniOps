// The summary strip above the batch list.
//
// Scoped to whatever the filters currently match — search, material class,
// status — not to the whole warehouse, and computed server-side over every
// matching row rather than over the page on screen.
//
// ★ It arrives in the SAME response as the rows it summarises. Two endpoints
// taking the same filters drift apart, and a headline disagreeing with the
// table beneath it is a discrepancy nobody can explain and nothing reports —
// which has already happened once on this page (the aging cards).
//
// ★ ONE ROW PER UNIT. The warehouse holds kilograms, pieces, each, rolls and
// centipoise; packaging alone spans five of them. Adding them together
// produces a number that describes nothing. Raw ingredients are all KGM, so
// the default view is a single row and reads like a plain dashboard.
import { AlertTriangle, Info } from 'lucide-react'
import { cn, formatDate } from '@/lib/utils'
import { isPositiveQty, qty, type InventorySummaryLine } from './inventoryApi'

import { CellButton, TBody, THead, Table, TableScroll, Td, Th, Tr, Card } from '@uniops/shell'
/** Add whole days to a 'YYYY-MM-DD' on a UTC clock — never through the local
 *  timezone, which shifts a date-only value by a day. */
function shiftIso(iso: string, days: number): string {
  const [y, m, d] = iso.slice(0, 10).split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d) + days * 86_400_000).toISOString().slice(0, 10)
}

export function InventorySummary({
  summary, asOf, warningDays, isLoading, expiringFilterActive, onToggleExpiring,
}: {
  summary: InventorySummaryLine[]
  asOf: string | undefined
  warningDays: number
  isLoading: boolean
  expiringFilterActive: boolean
  /** Called with the exact window the server used, so clicking the tile shows
   *  the same rows it counted. Null clears the filter. */
  onToggleExpiring: (window: { after: string; before: string } | null) => void
}) {
  if (isLoading) {
    return (
      <Card inset className="p-4">
        <p className="text-xs text-fg-muted">Loading totals…</p>
      </Card>
    )
  }
  if (summary.length === 0) {
    return null
  }

  const multiUnit = summary.length > 1

  return (
    <Card inset>
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-line-subtle px-4 py-2">
        <h2 className="text-sm font-semibold text-fg">
          Totals for what you are looking at
        </h2>
        <span className="text-2xs text-fg-muted">
          every matching row, not just this page
        </span>
      </div>

      {/* ISS-0322: scrolls sideways only on a narrow window, inside the card */}
      <TableScroll scroll="x" bare>
        <Table fit density="compact" className="min-w-full">
          <THead>
            <Tr>
              {/* The unit column only earns its space when there is more than
                  one unit in scope; with a single unit it rides along with the
                  numbers instead. */}
              {multiUnit && <Th>Unit</Th>}
              <Th align="right">Total</Th>
              <Th align="right">Available</Th>
              <Th align="right">Expired</Th>
              <Th align="right">Blocked</Th>
              <Th align="right">
                Expiring in {warningDays} days
              </Th>
            </Tr>
          </THead>
          <TBody>
            {summary.map((line) => {
              const unit = line.uom ?? 'no unit'
              const hasExpiring = isPositiveQty(line.expiring_soon_qty)
              return (
                <Tr key={unit}>
                  {multiUnit && (
                    <Td className="text-xs font-medium text-fg-secondary">
                      {line.uom ?? (
                        // 495 lots belong to materials the master has no row
                        // for. Saying so beats an empty cell that reads as a
                        // rendering fault.
                        <span className="text-fg-muted">no unit on file</span>
                      )}
                    </Td>
                  )}
                  <Metric value={line.total_qty} unit={unit} showUnit={!multiUnit}
                    sub={`${line.batches.toLocaleString('en-US')} batches · ${line.lots.toLocaleString('en-US')} lots`} />
                  <Metric value={line.available_qty} unit={unit} showUnit={!multiUnit}
                    tone="good" />
                  <Metric value={line.expired_qty} unit={unit} showUnit={!multiUnit}
                    tone={isPositiveQty(line.expired_qty) ? 'bad' : undefined} />
                  <Metric value={line.blocked_qty} unit={unit} showUnit={!multiUnit}
                    tone={isPositiveQty(line.blocked_qty) ? 'bad' : undefined} />
                  <Td align="right">
                    <CellButton
                      align="end"
                      disabled={!asOf || (!hasExpiring && !expiringFilterActive)}
                      aria-pressed={expiringFilterActive}
                      onClick={() => {
                        if (!asOf) return
                        onToggleExpiring(expiringFilterActive ? null : {
                          // The server counted `expiry >= as_of` (FR-STK-02:
                          // expiring today is still available) and
                          // `expiry < as_of + N`, and both API bounds are
                          // exclusive — so this window is the same set the
                          // tile counted, not an approximation of it.
                          after: shiftIso(asOf, -1),
                          before: shiftIso(asOf, warningDays),
                        })
                      }}
                      className={cn(
                        'ml-auto block h-auto w-auto rounded-md px-2 py-1 hover:text-current disabled:opacity-100',
                        expiringFilterActive && 'bg-warning-soft ring-1 ring-warning-solid',
                        hasExpiring && !expiringFilterActive && 'hover:bg-warning-soft',
                        !hasExpiring && !expiringFilterActive && 'cursor-default hover:bg-transparent',
                      )}
                      title={hasExpiring
                        ? (expiringFilterActive
                          ? 'Showing only these — click to clear'
                          : 'Show only the batches expiring in this window')
                        : undefined}
                    >
                      <span className={cn('block text-lg font-semibold tabular-nums',
                        hasExpiring ? 'text-warning-fg' : 'text-fg-muted')}>
                        {qty(line.expiring_soon_qty)}
                        {!multiUnit && (
                          <span className="ml-1 text-xs font-normal text-fg-muted">{unit}</span>
                        )}
                      </span>
                      <span className="block text-2xs text-fg-muted">
                        {line.expiring_soon_batches.toLocaleString('en-US')} batches
                      </span>
                    </CellButton>
                  </Td>
                </Tr>
              )
            })}
          </TBody>
        </Table>
      </TableScroll>

      <p className="flex items-start gap-1.5 border-t border-line-subtle px-4 py-2 text-2xs text-fg-muted">
        <Info aria-hidden className="mt-0.5 h-3 w-3 shrink-0 text-fg-muted" />
        <span>
          These overlap and do not add up to the total — expired stock is usually
          blocked too, and stock expiring soon is still available today.
          {' '}<strong>Blocked</strong> is the warehouse's own hold (QLT_STS 01);
          material still under inspection is not counted as blocked.
          {asOf && <> Shelf life is measured from {formatDate(asOf)}.</>}
        </span>
      </p>

      {summary.length > 1 && (
        <p className="flex items-start gap-1.5 border-t border-line-subtle px-4 py-2 text-2xs text-fg-muted">
          <AlertTriangle aria-hidden className="mt-0.5 h-3 w-3 shrink-0 text-fg-muted" />
          <span>
            This selection spans {summary.length} units of measure, so the totals
            are shown per unit — adding kilograms to pieces would produce a number
            that means nothing.
          </span>
        </p>
      )}
    </Card>
  )
}

function Metric({
  value, unit, showUnit, tone, sub,
}: {
  value: string
  unit: string
  showUnit: boolean
  tone?: 'good' | 'bad'
  sub?: string
}) {
  return (
    <Td align="right" className="whitespace-nowrap">
      <span className={cn(
        'block text-lg font-semibold tabular-nums',
        tone === 'good' && 'text-success-fg',
        tone === 'bad' && 'text-danger-fg',
        !tone && 'text-fg',
      )}>
        {qty(value)}
        {showUnit && <span className="ml-1 text-xs font-normal text-fg-muted">{unit}</span>}
      </span>
      {sub && <span className="block text-2xs text-fg-muted">{sub}</span>}
    </Td>
  )
}
