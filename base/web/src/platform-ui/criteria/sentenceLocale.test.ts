// The rule words do not depend on the browser's locale data (co, 2026-12-18): with Intl and toLocaleString made to
// answer something else, the sentence is the same, so the page says what the server says.
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RuleFieldInfo } from '../identity/client'
import { ruleSentence } from './sentence'

const FIELDS = [
  { name: 'amount', label: 'Amount', kind: 'number', tree: null, ops: ['gte'], choices: [], variables: [], currency: 'CAD' },
  { name: 'day', label: 'Day', kind: 'date', tree: null, ops: ['gte'], choices: [], variables: [] },
] as unknown as RuleFieldInfo[]
const PARTS = { who: ['Finance'], verb: 'settle', one: 'invoice', many: 'invoices', from: ['Sent'],
  criteria: { all: [{ field: 'amount', op: 'gte', value: 1234567.5 }, { field: 'day', op: 'gte', value: '2026-09-05' }] } }
const WANT = 'Finance can settle an invoice while it is Sent, for invoices where Amount is at least CAD 1,234,567.50, and Day is on or after Sep 5, 2026.'

afterEach(() => vi.restoreAllMocks())

describe('the rule words without locale data', () => {
  it('the same sentence when Intl and toLocaleString answer otherwise', () => {
    expect(ruleSentence(PARTS, FIELDS)).toBe(WANT)
    vi.spyOn(Number.prototype, 'toLocaleString').mockReturnValue('1.234.567,50')
    vi.spyOn(Date.prototype, 'toLocaleDateString').mockReturnValue('5 sept. 2026')
    // `format` is a getter on these prototypes: it hands back the bound function
    // (typed as a plain property: TypeScript declares `format` as a method)
    type Getter = Record<'format', unknown>
    vi.spyOn(Intl.DateTimeFormat.prototype as unknown as Getter, 'format', 'get').mockReturnValue(() => 'Sept 5, 2026')
    vi.spyOn(Intl.NumberFormat.prototype as unknown as Getter, 'format', 'get').mockReturnValue(() => '1 234 567,50')
    expect((1).toLocaleString()).toBe('1.234.567,50')                       // the mocks are live
    expect(new Intl.DateTimeFormat('en-CA').format(0)).toBe('Sept 5, 2026')
    expect(ruleSentence(PARTS, FIELDS)).toBe(WANT)
  })
})
