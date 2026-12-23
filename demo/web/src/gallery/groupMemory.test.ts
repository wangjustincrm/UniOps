// The gallery's companies answer a grouped list as the server does: every group with its count, and each group's own
// rows read on their own (`within`), with no groups or totals of their own.
import { expect, it } from 'vitest'
import { companiesClient } from './memoryClient'

it("each group's within read gives exactly its count, and only its rows", async () => {
  for (const group of [[{ field: 'city' }], [{ field: 'status', desc: true }, { field: 'currency' }]]) {
    const whole = await companiesClient.list({ page: 1, pageSize: 1, group })
    expect(whole.groups?.length).toBeGreaterThan(1)  // the case is real: more than one group
    for (const g of whole.groups ?? []) {
      const inside = await companiesClient.list({ page: 1, pageSize: 500, group, within: g.key })
      expect(inside.total).toBe(g.count)
      expect(inside.items).toHaveLength(g.count)
      expect(inside.groups).toBeUndefined()
      for (const r of inside.items) group.forEach((k, i) => expect((r as unknown as Record<string, unknown>)[k.field]).toBe(g.key[i]))
    }
  }
  const none = await companiesClient.list({ page: 1, pageSize: 50, group: [{ field: 'city' }], within: ['Nowhere'] })
  expect(none.total).toBe(0)  // deny: a group that is not there
})
