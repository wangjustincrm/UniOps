// Rule words on the web against the cases both renderers share (base/shared/sentences.json; the server's twin is
// base/backend/tests/test_sentences.py). Read with import.meta.glob, so no import climbs out of the library.
import { describe, expect, it } from 'vitest'
import type { RuleFieldInfo, RuleNode } from '../identity/client'
import { describe as words } from '../identity/dataRules'
import { MODE_NOTE, opNote, variableNote } from './criteriaNotes'
import type { StepNode } from './flow/stepModel'
import { countWays, stepsSummary } from './flow/stepSummary'
import { holders, notificationSentence, ruleSentence, type NotificationParts, type RuleParts } from './sentence'

interface Cases {
  fields: Record<string, RuleFieldInfo[]>
  conditions: { name: string; fields: string; node: RuleNode | null; words: string }[]
  rules: { name: string; fields: string; parts: RuleParts; sentence: string }[]
  notifications: { name: string; fields: string; parts: NotificationParts; sentence: string }[]
  notes: { op?: string; kind?: string; var?: string; mode?: string; note: string }[]
  steps: { name: string; fields: string; steps: StepNode | null; summary: [number, string][] }[]
}
const files = import.meta.glob<Cases>('../../../../shared/sentences.json', { eager: true, import: 'default' })
const CASES = Object.values(files)[0]

describe('rule words (the shared cases)', () => {
  it('the shared file is read and has cases of every kind', () => {
    expect(CASES.conditions.length).toBeGreaterThanOrEqual(20)
    expect(CASES.rules.length).toBeGreaterThanOrEqual(6)
    expect(CASES.notifications.length).toBeGreaterThanOrEqual(4)
    expect(CASES.notes.length).toBeGreaterThanOrEqual(8)
  })
  it.each(CASES.conditions.map((c) => [c.name, c] as const))('a condition: %s', (_, c) => {
    expect(words(c.node, CASES.fields[c.fields])).toBe(c.words)
  })
  it.each(CASES.rules.map((c) => [c.name, c] as const))('a rule: %s', (_, c) => {
    expect(ruleSentence(c.parts, CASES.fields[c.fields])).toBe(c.sentence)
  })
  it.each(CASES.notifications.map((c) => [c.name, c] as const))('a notification rule: %s', (_, c) => {
    expect(notificationSentence(c.parts, CASES.fields[c.fields])).toBe(c.sentence)
  })
  it.each(CASES.notes.map((c) => [c.note || 'none', c] as const))('a note: %s', (_, c) => {
    if (c.mode) expect(MODE_NOTE[c.mode]).toBe(c.note)
    else if (c.var !== undefined) expect(variableNote(c.var)).toBe(c.note)
    else expect(opNote(c.op!, c.kind)).toBe(c.note)
  })
  it.each(CASES.steps.map((c) => [c.name, c] as const))('the steps of a rule: %s', (_, c) => {
    const said = stepsSummary(c.steps, { criteria: (n) => words(n.criteria, CASES.fields[c.fields]), action: (n) => `Send e-mail ${n.config.said}` })
    expect(said.map((l) => [l.level, l.text])).toEqual(c.summary)
    // a line for every way through: each ends in what is done, or in nothing
    expect(said.filter((l) => !l.text.endsWith(':') && !l.text.startsWith('Always')).length).toBeGreaterThanOrEqual(countWays(c.steps) - 1)
  })
  it('holders: two names, then "and N more"', () => {
    expect(holders(['A', 'B', 'C'])).toBe('A, B and 1 more')
  })
})
