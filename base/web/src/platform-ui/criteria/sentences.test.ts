// Rule words on the web against the cases both renderers share (base/shared/sentences.json; the server's twin is
// base/backend/tests/test_sentences.py). Read with import.meta.glob, so no import climbs out of the library.
import { describe, expect, it } from 'vitest'
import type { RuleFieldInfo, RuleNode } from '../identity/client'
import { describe as words } from '../identity/dataRules'
import { MODE_NOTE, opNote, variableNote } from './criteriaNotes'
import { holders, ruleSentence, type RuleParts } from './sentence'

interface Cases {
  fields: Record<string, RuleFieldInfo[]>
  conditions: { name: string; fields: string; node: RuleNode | null; words: string }[]
  rules: { name: string; fields: string; parts: RuleParts; sentence: string }[]
  notes: { op?: string; kind?: string; var?: string; mode?: string; note: string }[]
}
const files = import.meta.glob<Cases>('../../../../shared/sentences.json', { eager: true, import: 'default' })
const CASES = Object.values(files)[0]

describe('rule words (the shared cases)', () => {
  it('the shared file is read and has cases of every kind', () => {
    expect(CASES.conditions.length).toBeGreaterThanOrEqual(20)
    expect(CASES.rules.length).toBeGreaterThanOrEqual(6)
    expect(CASES.notes.length).toBeGreaterThanOrEqual(8)
  })
  it.each(CASES.conditions.map((c) => [c.name, c] as const))('a condition: %s', (_, c) => {
    expect(words(c.node, CASES.fields[c.fields])).toBe(c.words)
  })
  it.each(CASES.rules.map((c) => [c.name, c] as const))('a rule: %s', (_, c) => {
    expect(ruleSentence(c.parts, CASES.fields[c.fields])).toBe(c.sentence)
  })
  it.each(CASES.notes.map((c) => [c.note || 'none', c] as const))('a note: %s', (_, c) => {
    if (c.mode) expect(MODE_NOTE[c.mode]).toBe(c.note)
    else if (c.var !== undefined) expect(variableNote(c.var)).toBe(c.note)
    else expect(opNote(c.op!, c.kind)).toBe(c.note)
  })
  it('holders: two names, then "and N more"', () => {
    expect(holders(['A', 'B', 'C'])).toBe('A, B and 1 more')
  })
})
