import type { RuleFieldInfo } from '../identity/client'
import { blankValue, type Line } from '../identity/dataRules'

/** "A value" among the variables a line may take its value from. */
export const LITERAL = '__value__'
export const isVar = (v: unknown): v is { var: string; days?: number } => typeof v === 'object' && v !== null && 'var' in v

/** What "Add criteria" adds: the first field, its plainest operator, no value yet. */
export function newLine(fields: RuleFieldInfo[]): Line {
  const f = fields[0], op = f.ops.includes('eq') ? 'eq' : f.ops[0]
  return { kind: 'line', atom: { field: f.name, op, value: blankValue(op) } }
}
