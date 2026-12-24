import { describe, expect, it } from 'vitest'

// The base's label rule (base-ui markRule.test.ts) for the demo's own pages: in a file with a server list
// (ListPage / CrudPage / QueryTable, or columns and no LocalTable) every label is a Mark, never a plain Badge.
const files = import.meta.glob<string>(['./**/*.tsx', '!./**/*.test.tsx'], { query: '?raw', import: 'default', eager: true })

describe("the demo's list labels", () => {
  it('are Marks, never plain Badges', () => {
    const list = Object.entries(files).filter(([, s]) =>
      /<(ListPage|CrudPage|QueryTable)\b/.test(s) || (s.includes('ColumnDef') && !s.includes('LocalTable')))
    expect(list.map(([f]) => f)).toEqual(expect.arrayContaining(['./contacts/ContactsPage.tsx', './gallery/sections/live.tsx']))
    expect(list.filter(([, s]) => /<Badge\b/.test(s)).map(([f]) => f)).toEqual([])
  })
})
