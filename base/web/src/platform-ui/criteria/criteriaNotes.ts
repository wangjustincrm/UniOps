/** The short note under each choice of the criteria editor (components.md §1), generated from the operator, the
 *  field's kind and the variable: never written per field. The server's twin is uniops_base/sentences.py
 *  (NOTES), checked against base/shared/sentences.json. */

export const MODE_NOTE: Record<string, string> = {
  all: 'Every line must be true.',
  any: 'At least one line must be true.',
  none: 'No line may be true.',
}

const OP_NOTE: Record<string, string> = {
  eq: 'Exactly this value.',
  in: 'Any one of the values picked.',
  contains: 'The text appears anywhere in it (upper or lower case alike).',
  starts_with: 'The text begins with it (upper or lower case alike).',
  under: 'The unit itself and every unit below it.',
  is_empty: 'No value has been set.',
  between: 'Both ends count. Leave one end empty for "from" or "up to".',
}
const DATE_NOTE: Record<string, string> = {
  gt: 'The day itself does not count.', gte: 'The day itself counts.',
  lt: 'The day itself does not count.', lte: 'The day itself counts.',
}
const NUMBER_NOTE: Record<string, string> = {
  gt: 'The value itself does not count.', gte: 'The value itself counts.',
  lt: 'The value itself does not count.', lte: 'The value itself counts.',
}

/** The note under an operator, in the words of the field's kind ('' when it needs none). */
export function opNote(op: string, kind: string | undefined): string {
  if (kind === 'date' || kind === 'datetime') return DATE_NOTE[op] ?? OP_NOTE[op] ?? ''
  if (kind === 'number') return NUMBER_NOTE[op] ?? OP_NOTE[op] ?? ''
  return OP_NOTE[op] ?? ''
}

const VAR_NOTE: Record<string, string> = {
  'me.user_id': 'Whoever is using it at the time.',
  'me.org_units': "The person's own units at the time it is used.",
  'me.managed_units': 'The units the person manages at the time it is used.',
  'me.managed_people': 'The people the person manages, and the person.',
  'source.org_unit': 'The unit through which the person holds this role.',
  today: 'The day it is used, not the day it was saved.',
}

/** The note under a variable value ("Me", "My organization units", "Today"); a unit attribute's has its own words. */
export function variableNote(name: string): string {
  if (VAR_NOTE[name]) return VAR_NOTE[name]
  if (name.startsWith('me.unit_attr.')) return "Read from the person's unit at the time it is used."
  return ''
}
