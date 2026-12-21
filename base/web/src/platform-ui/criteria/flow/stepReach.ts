import type { RuleFieldInfo, RuleNode } from '../../identity/client'
import { describe } from '../../identity/dataRules'
import { branchesOf, childAt, type StepNode } from './stepModel'
import { hasCriteria, stepName, type StepActionKind } from './stepWords'

// Which records an action reaches is what the checks before it let through. A move or a removal can change that without
// a word of the action itself changing, so the builder says it (components.md §8), the same in both views.

/** One check a record has to pass on the way to a step, and the side it takes there. */
export interface Condition { criteria: RuleNode; matches: boolean }

/** Every action with the conditions it stands under, outermost first. */
export function reach(steps: StepNode | null, under: Condition[] = [], out = new Map<string, { node: StepNode; under: Condition[] }>()) {
  if (!steps) return out
  if (steps.kind === 'action') out.set(steps.id, { node: steps, under })
  for (const b of branchesOf(steps)) {
    reach(childAt(steps, b), steps.kind === 'check' ? [...under, { criteria: steps.criteria, matches: b === 'then' }] : under, out)
  }
  return out
}

/** The order of the checks and one asked twice change nothing. */
const same = (list: Condition[]) => JSON.stringify([...new Set(list.map((c) => JSON.stringify([c.criteria, c.matches])))].sort())

function when(list: Condition[], fields: RuleFieldInfo[]): string {
  const said = list.map(({ criteria, matches }) => {
    const words = hasCriteria(criteria) ? describe(criteria, fields) : 'a check without criteria matches'
    return matches ? (list.length > 1 && /, (and|or) /.test(words) ? `(${words})` : words) : `not (${words})`
  })
  return [...new Set(said)].join(', and ')
}

/** What an edit did to who its actions reach, one sentence per action (at most `most`, then "and N more"); none: nothing
 *  changed for any action that is still there. */
export function reachChanges(before: StepNode | null, after: StepNode | null, fields: RuleFieldInfo[], kinds: StepActionKind[], most = 2): string[] {
  const was = reach(before)
  const out: string[] = []
  for (const [id, { node, under }] of reach(after)) {
    const old = was.get(id)?.under
    if (!old || same(old) === same(under)) continue
    const name = stepName(node, fields, kinds)
    out.push(!under.length ? `${name}: now runs for every record, not only when ${when(old, fields)}.`
      : !old.length ? `${name}: now runs only when ${when(under, fields)}, no longer for every record.`
        : `${name}: now runs when ${when(under, fields)}; before, when ${when(old, fields)}.`)
  }
  return out.length > most ? [...out.slice(0, most), `And ${out.length - most} more action${out.length - most === 1 ? '' : 's'} changed in the same way.`] : out
}
