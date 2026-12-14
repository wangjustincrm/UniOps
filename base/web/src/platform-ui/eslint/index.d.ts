// Types of the guardrails preset (index.js): plain JavaScript so an eslint.config.js loads it without a build.
import type { Linter } from 'eslint'

export type GuardrailKind = 'pages' | 'features' | 'other'

export interface GuardrailExemption {
  files: string[]
  groups: string[]
  /** Why these files may do what the groups forbid: required, and shown as the config block's name. */
  why: string
}

export interface GuardrailOptions {
  ui?: string
  src?: string[]
  shell?: string[]
  features?: string[]
  pages?: string[]
  tests?: string[]
  library?: { dir: string; alias: string }
  exemptions?: GuardrailExemption[]
}

export const KINDS: Record<GuardrailKind, string[]>
export const GROUP_NAMES: string[]
/** The rule a group runs as ('RAW_TABLES' → 'guardrails/raw-tables'). */
export function ruleId(group: string): string
/** Throws when ESLint's builtinRules lacks a core rule the groups run as. */
export function checkCoreRules(rules: { get(name: string): unknown } | undefined): void
export function guardrails(options?: GuardrailOptions): Linter.Config[]
