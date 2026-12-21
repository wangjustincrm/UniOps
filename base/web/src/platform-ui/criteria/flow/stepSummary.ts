import { branchesOf, childAt, type ActionNode, type CheckNode, type StepNode } from './stepModel'

// "What this rule does" (components.md §8): the whole tree in words, a line for every branch. Made from the steps, never
// written by hand. The server says the same (base/shared/sentences.json, "steps").

/** One line; `level`: how deep it stands under the lines before it. */
export interface SummaryLine { level: number; text: string }
export interface SummaryWords {
  /** A check's criteria in words. */
  criteria: (n: CheckNode) => string
  /** An action in words, as a sentence would start with it: "Send e-mail to the owner". */
  action: (n: ActionNode) => string
}

/** "Send e-mail" inside a sentence: "send e-mail"; "SMS" stays. */
const inside = (s: string) => (/^[A-Z][a-z]/.test(s) ? s[0].toLowerCase() + s.slice(1) : s)
const ALWAYS = 'Always'

export function stepsSummary(steps: StepNode | null, words: SummaryWords): SummaryLine[] {
  const out: SummaryLine[] = []
  const say = (first: StepNode | null, lead: string, level: number): void => {
    const done: string[] = []
    let n = first
    for (; n?.kind === 'action'; n = n.next) done.push(inside(words.action(n)))
    if (!first) out.push({ level, text: `${lead}: nothing happens.` })
    else if (done.length) out.push({ level, text: `${lead}: ${done.join('; then ')}.` })
    if (n?.kind !== 'check') return
    // Straight after Otherwise it is one more try on the same level; after a condition or an action it hangs under them.
    const chained = !done.length && lead === 'Otherwise', top = lead === ALWAYS
    if (!done.length && !chained && !top) out.push({ level, text: `${lead}:` })
    const under = chained || top ? level : level + 1
    say(n.then, `${chained ? 'Otherwise, if' : 'If'} ${words.criteria(n)}`, under)
    say(n.otherwise, 'Otherwise', under)
  }
  if (!steps) return [{ level: 0, text: 'Nothing happens.' }]
  say(steps, ALWAYS, 0)
  return out
}

/** How many ways there are through the steps: every one of them is in the summary. */
export function countWays(n: StepNode | null): number {
  return n ? branchesOf(n).reduce((sum, b) => sum + countWays(childAt(n, b)), 0) : 1
}
