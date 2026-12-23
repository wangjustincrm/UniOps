import { describe, expect, it } from 'vitest'

// The label rule (user 2026-12-23: "if something is not searchable and it is only a label we need to show it
// differently"): in a server list's cells every label is a Mark, which says whether the list can find it — a mark
// with its filter (column meta `marks`), the column's own value ('column'), or shown only (null: grey, dashed).
// A plain Badge there would look searchable with nobody having decided. Record pages and LocalTables (no server
// search) are not lists: their badges stay.
const features = import.meta.glob<string>(['../features/**/*.tsx', '!../**/*.test.tsx'], { query: '?raw', import: 'default', eager: true })
const cells = import.meta.glob<string>('./primitives/cells.tsx', { query: '?raw', import: 'default', eager: true })
// Cell components a list column renders, kept outside the column files.
const LIST_CELLS = ['../features/orders/actions/OrderPayment.tsx', '../features/configuration/connections/HealthBadge.tsx',
  '../features/configuration/connections/SchedulerState.tsx']

describe('labels in list cells', () => {
  it('are Marks, never plain Badges', () => {
    const listFiles = Object.entries(features).filter(([f, s]) =>
      f.includes('/cells/') || LIST_CELLS.includes(f)
      // a file with a server list (ListPage / CrudPage), or with columns and no LocalTable (columns a list imports)
      || /<(ListPage|CrudPage)\b/.test(s) || (s.includes('ColumnDef') && !s.includes('LocalTable')))
    expect(listFiles.length).toBeGreaterThan(15)  // the scan finds the list files (a positive check, not "nothing found")
    expect(LIST_CELLS.every((f) => f in features)).toBe(true)
    const offenders = listFiles.filter(([, s]) => /<Badge\b/.test(s)).map(([f]) => f)
    expect(offenders).toEqual([])
    // A StatusCell in a column shows that column's own value, so the column must be searchable: drawn from a field
    // (accessorKey) or from fields (meta.fields). Not in a sheet's badges / detail rows. The Orders status cell is the
    // Status column's own label (order_status_label of order_status).
    const unsearched = listFiles.filter(([f]) => !f.endsWith('/cells/OrderStatusCells.tsx')).flatMap(([f, s]) => {
      const lines = s.split('\n')
      return lines.flatMap((l, i) => !l.includes('<StatusCell') || /badges=|key=/.test(l) ? []
        : /accessorKey|fields:/.test(lines.slice(Math.max(0, i - 4), i + 1).join('\n')) ? [] : [`${f}:${i + 1}`])
    })
    expect(unsearched).toEqual([])
    // StatusCell's Badge is the column's own value by definition: the one Badge left in the list cells.
    const own = Object.values(cells)[0]
    expect(own.match(/<Badge\b/g)).toHaveLength(1)
    expect(own).toMatch(/<Badge variant=\{tone \?\? statusTone\(value\)\}/)
  })
})
