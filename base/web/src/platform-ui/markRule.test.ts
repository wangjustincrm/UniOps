import { describe, expect, it } from 'vitest'

// The label rule (2026-12-23): in a server list's cells every label is a
// Mark, which says whether the list can find it — a mark with its filter (column meta `marks`), the column's own value
// ('column'), or shown only (null: grey, dashed). A plain Badge there would look searchable with nobody having decided.
// Pages with LocalTables only (no server search) are not lists: their badges stay.
const files = import.meta.glob<string>(['./**/*.tsx', '!./**/*.test.tsx', '!./primitives/**'], { query: '?raw', import: 'default', eager: true })
const cells = import.meta.glob<string>('./primitives/cells.tsx', { query: '?raw', import: 'default', eager: true })

/** A file with a server list (ListPage / CrudPage / QueryTable), or with columns and no LocalTable (columns a list imports). */
export const listFilesOf = (all: Record<string, string>) => Object.entries(all).filter(([, s]) =>
  /<(ListPage|CrudPage|QueryTable)\b/.test(s) || (s.includes('ColumnDef') && !s.includes('LocalTable')))

/** A status drawn in a column shows that column's own value, so the column must be searchable: drawn from a field
 *  (accessorKey) or from fields (meta.fields). Not in a sheet's badges. A StatusCell anywhere; a
 *  StatusBadge too, where a column's `cell:` draws it. QueryTable draws a field's own value: not scanned. */
export const unsearchedStatus = (list: [string, string][]) => list.filter(([f]) => f !== './patterns/QueryTable.tsx').flatMap(([f, s]) => {
  const lines = s.split('\n')
  const status = (l: string) => /<StatusCell\b/.test(l) || (/<StatusBadge\b/.test(l) && /\bcell:/.test(l))
  return lines.flatMap((l, i) => !status(l) || /badges=|key=/.test(l) ? []
    : /accessorKey|fields:/.test(lines.slice(Math.max(0, i - 4), i + 1).join('\n')) ? [] : [`${f}:${i + 1}`])
})

describe('labels in list cells', () => {
  it('are Marks, never plain Badges; a status is its column\'s own field', () => {
    const list = listFilesOf(files)
    expect(list.length).toBeGreaterThan(8)  // the scan finds the list files (a positive check, not "nothing found")
    expect(list.map(([f]) => f)).toEqual(expect.arrayContaining(['./files/FilesPage.tsx', './tasks/AllTasksPage.tsx', './patterns/AuditLogPage.tsx']))
    expect(list.filter(([, s]) => /<Badge\b/.test(s)).map(([f]) => f)).toEqual([])
    expect(unsearchedStatus(list)).toEqual([])
    // StatusCell's Badge is the column's own value by definition: the one Badge left in the list cells.
    const own = Object.values(cells)[0]
    expect(own.match(/<Badge\b/g)).toHaveLength(1)
    expect(own).toMatch(/<Badge variant=\{tone \?\? statusTone\(value\)\}/)
  })

  it('the scan is not blind: a plain Badge and a status off its field are caught', () => {
    const bad = { './x/Page.tsx': "const c: ColumnDef<R>[] = [{ id: 'a', cell: () => <Badge variant=\"info\">A</Badge> },\n  { id: 'b', header: 'B',\n\n\n\n cell: () => <StatusBadge status=\"x\" map={M} /> }]",
      './x/Q.tsx': 'ColumnDef\n<StatusCell value={v} />' }
    const list = listFilesOf(bad)
    expect(list.filter(([, s]) => /<Badge\b/.test(s)).map(([f]) => f)).toEqual(['./x/Page.tsx'])
    expect(unsearchedStatus(list)).toEqual(['./x/Page.tsx:6', './x/Q.tsx:2'])
    expect(listFilesOf({ './y.tsx': 'ColumnDef <LocalTable rows={r} /> <Badge>x</Badge>' })).toEqual([])  // a LocalTable page: not a list
  })

  it('and not over-eager: a status drawn from its own field passes, and a sheet outside any list is not scanned', () => {
    const good = { './x/Own.tsx': "const c: ColumnDef<R>[] = [{ accessorKey: 'state', header: 'State',\n  cell: ({ row }) => <StatusBadge status={row.original.state} map={M} /> },\n"
      + "  { id: 'pay', meta: { fields: ['paid', 'due'] }, cell: ({ row }) => <StatusCell value={row.original.paid} /> }]" }
    const list = listFilesOf(good)
    expect(list.map(([f]) => f)).toEqual(['./x/Own.tsx'])  // it is scanned
    expect(unsearchedStatus(list)).toEqual([])  // and passes
    const sheet = { './x/Sheet.tsx': "export function Sheet() { return <StatusBadge status={s} map={M} /> }\n  // cell: a record's header" }
    expect(listFilesOf(sheet)).toEqual([])
  })
})
