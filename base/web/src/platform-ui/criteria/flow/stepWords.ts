import type { ComponentType, ReactNode } from 'react'
import type { RuleFieldInfo, RuleNode } from '../../identity/client'
import { describe, toGroup } from '../../identity/dataRules'
import type { ActionNode, Branch, StepNode } from './stepModel'

// The step builder's words and what a page gives it (components.md §8). Nothing here knows a domain.

/** A kind of action, as the page offers it: a new kind is one more entry, nothing in the builder changes. */
export interface StepActionKind {
  /** What the tree stores in `action`. */
  key: string
  label: string
  icon?: ReactNode
  /** What it does, in a sentence or two (the card's Help and the add menu). */
  help: string
  /** The config in words, read after the label: "to the owner". */
  describe: (config: Record<string, unknown>) => string
  editor: ComponentType<{ config: Record<string, unknown>; onChange: (config: Record<string, unknown>) => void }>
  /** The config a new one starts with (default: empty). */
  first?: Record<string, unknown>
  /** What still keeps it from being saved, in words (null: nothing). */
  problem?: (config: Record<string, unknown>) => string | null
}

/** What starts the rule: "When a contact is archived". */
export interface StepStart { title: string; help?: string }

export const CHECK_TITLE = 'Check if…'
export const CHECK_HELP = 'Looks at the record. When it matches the criteria, the Then steps are done; when it does not, the Otherwise steps.'
export const NO_STEP = 'Nothing happens'
export const BRANCH_LABEL: Record<Branch, string> = { then: 'Then', otherwise: 'Otherwise', next: 'Then' }

/** A check's criteria as the lines a card shows, with the word between them. */
export interface CriteriaWords { lead: string | null; join: 'AND' | 'OR'; lines: string[] }
export function criteriaWords(criteria: RuleNode, fields: RuleFieldInfo[]): CriteriaWords {
  const g = toGroup(criteria)
  const list = 'all' in criteria ? criteria.all : 'any' in criteria ? criteria.any
    : 'not' in criteria ? ('any' in criteria.not ? criteria.not.any : [criteria.not]) : [criteria]
  return { lead: g.mode === 'none' ? 'None of:' : null, join: g.mode === 'all' ? 'AND' : 'OR', lines: list.map((n) => describe(n, fields)) }
}
export const hasCriteria = (criteria: RuleNode): boolean => toGroup(criteria).items.length > 0

/** An action nobody offers any more reads as its key, not as nothing. */
export const actionTitle = (n: ActionNode, kinds: StepActionKind[]): string =>
  kinds.find((k) => k.key === n.action)?.label ?? `${n.action} (no longer offered)`

/** A step in one line: its name for a screen reader, a link to it, a question about it. */
export function stepName(n: StepNode, fields: RuleFieldInfo[], kinds: StepActionKind[]): string {
  if (n.kind === 'check') return hasCriteria(n.criteria) ? `Check if ${describe(n.criteria, fields)}` : 'Check without criteria'
  const said = kinds.find((k) => k.key === n.action)?.describe(n.config)
  return [actionTitle(n, kinds), said].filter(Boolean).join(' ')
}
