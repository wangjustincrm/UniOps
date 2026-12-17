import { describe, expect, it } from 'vitest'
import type { DataRuleType, RuleNode } from './index'
import { describe as words, toGroup, toNode } from './identity/dataRules'
import { formatDate } from './primitives/format'

// Data access (P1.2 slice 1): the condition's round trip and its words. The cells themselves are the role screen's
// matrix now (identityAccess.test.tsx).

const TYPES: DataRuleType[] = [
  { key: 'contacts.contact', label: 'Contact', module: 'contacts', actions: [],
    fields: [
      { name: 'owner_id', label: 'Owner', kind: 'person', tree: null, ops: ['eq', 'in', 'is_empty'],
        choices: [{ value: 'u-ray', label: 'Ray Reader' }], variables: [{ name: 'me.user_id', label: 'Me', many: false, ops: ['eq', 'in'] }] },
      { name: 'city', label: 'City', kind: 'text', tree: null, ops: ['contains', 'eq', 'in', 'is_empty', 'starts_with'], choices: [], variables: [] },
    ] },
]
const OWN: RuleNode = { field: 'owner_id', op: 'eq', value: { var: 'me.user_id' } }

describe('the condition model', () => {
  const fields = TYPES[0].fields
  it('round-trips a stored condition unchanged (the server compares a delegated block verbatim)', () => {
    const shapes: RuleNode[] = [
      OWN,
      { any: [OWN, { field: 'city', op: 'eq', value: 'Toronto' }] },
      { all: [OWN, { not: { field: 'city', op: 'is_empty' } }] },
      { not: { any: [OWN, { field: 'city', op: 'contains', value: 'tor' }] } },
      { all: [{ any: [OWN, { field: 'city', op: 'in', value: ['A', 'B'] }] }, { field: 'city', op: 'starts_with', value: 'T' }] },
    ]
    for (const s of shapes) expect(toNode(toGroup(s))).toEqual(s)
    expect(toNode(toGroup(null))).toBeNull()
  })
  it('says a condition in words', () => {
    expect(words({ any: [OWN, { field: 'city', op: 'eq', value: 'Toronto' }] }, fields)).toBe('Owner is Me, or City is "Toronto"')
    expect(words({ not: { field: 'city', op: 'is_empty' } }, fields)).toBe('not (City is empty)')
    expect(words({ field: 'gone', op: 'eq', value: 1 }, fields)).toBe('gone (no longer offered) is 1')
    // as a list's chips say them: a flag Yes / No, a date as the tables show it (never the stored text)
    const info = (name: string, label: string, kind: string) => ({ name, label, kind, tree: null, ops: ['eq', 'gte'], choices: [], variables: [] })
    const more = [info('active', 'Active', 'bool'), info('since', 'Since', 'date')]
    expect(words({ field: 'active', op: 'eq', value: false }, more)).toBe('Active is No')
    expect(words({ field: 'since', op: 'gte', value: '2026-11-01' }, more)).toBe(`Since is on or after ${formatDate('2026-11-01')}`)
    expect(formatDate('2026-11-01')).not.toBe('2026-11-01')
    expect(words({ field: 'since', op: 'lte', value: '2026-11-01' }, more)).toBe(`Since is on or before ${formatDate('2026-11-01')}`)
    const amount = [info('amount', 'Amount', 'number')]  // a number keeps "at least" / "at most"
    expect(words({ field: 'amount', op: 'gte', value: 5 }, amount)).toBe('Amount is at least 5')
    expect(words({ field: 'amount', op: 'lte', value: 5 }, amount)).toBe('Amount is at most 5')
  })
})
