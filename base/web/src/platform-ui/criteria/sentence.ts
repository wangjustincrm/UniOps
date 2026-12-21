// A whole rule in one sentence (components.md §2): "Zone managers can approve a visit while it is Submitted, for visits
// where Zone is under My organization units; a reason is required." Made from the rule's data, never hand-written.
// The server says the same (uniops_base/sentences.py); both are tested against base/shared/sentences.json.
import type { RuleFieldInfo, RuleNode } from '../identity/client'
import { describe } from '../identity/dataRules'

/** A rule's parts, as /meta gives them. */
export interface RuleParts {
  /** Who may do it: the holders' labels (roles). */
  who?: string[]
  /** Only the system (a scheduler, an integration) does it, never a person. */
  system?: boolean
  /** The verb, plain: "approve". */
  verb: string
  /** The record, singular and plural, lower case: "visit" / "visits". */
  one: string
  many: string
  /** The states it starts from (none: any state). */
  from?: string[]
  /** Which records (none: every record it starts from). */
  criteria?: RuleNode | null
  reason?: 'none' | 'optional' | 'required'
  /** What follows it, in words: "the host is told". */
  then?: string[]
}

/** A notification rule's parts. */
export interface NotificationParts {
  /** What happens, in words: "a contact is deactivated". */
  happens: string
  steps: SaidStep | null
}
/** A step as the words need it: a check, or what an action does ("send e-mail to Ann"). */
export type SaidStep = { criteria: RuleNode; then: SaidStep | null; otherwise: SaidStep | null } | { does: string; next: SaidStep | null }

/** At most this many holders are named, then "and N more" (the full list is in the detail panel). */
export const MORE_AFTER = 2

const either = (items: string[]) => (items.length <= 2 ? items.join(' or ') : `${items.slice(0, -1).join(', ')} or ${items.at(-1)}`)

/** Who may do it: at most MORE_AFTER names, then "and N more"; none: "No role". */
export function holders(who: string[] = [], system = false): string {
  if (system) return 'Only the system'
  if (who.length === 0) return 'No role'
  if (who.length <= MORE_AFTER) return who.join(' or ')
  return `${who.slice(0, MORE_AFTER).join(', ')} and ${who.length - MORE_AFTER} more`
}

const and = (items: string[]) => (items.length <= 2 ? items.join(' and ') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`)

const hasCheck = (n: SaidStep | null): boolean => n !== null && ('criteria' in n || hasCheck(n.next))

/** Steps in words, every branch said (the server's steps_words). What is under Then stands in brackets when it holds a
 *  check of its own, so an "otherwise" is never read as another check's. */
export function stepsWords(n: SaidStep | null, fields: RuleFieldInfo[] = []): string {
  if (!n) return 'nothing happens'
  if (!('criteria' in n)) return n.does + (n.next ? `, then ${stepsWords(n.next, fields)}` : '')
  const then = stepsWords(n.then, fields)
  return `if ${describe(n.criteria, fields)}, ${hasCheck(n.then) ? `(${then})` : then}`
    + (n.otherwise ? `; otherwise, ${stepsWords(n.otherwise, fields)}` : '')
}

/** One sentence for a notification rule (the server's notification_sentence). */
export function notificationSentence(p: NotificationParts, fields: RuleFieldInfo[] = []): string {
  return `When ${p.happens}${p.steps && 'criteria' in p.steps ? ':' : ','} ${stepsWords(p.steps, fields)}.`
}

/** What an e-mail action does; nobody named: "send e-mail to nobody". */
export const emailWords = (tell: string[]): string => `send e-mail to ${and(tell.length ? tell : ['nobody'])}`

/** One sentence for a rule (the server's rule_sentence). */
export function ruleSentence(p: RuleParts, fields: RuleFieldInfo[] = []): string {
  const article = 'aeiou'.includes(p.one.slice(0, 1).toLowerCase()) && p.one ? 'an' : 'a'
  let s = `${holders(p.who, p.system)} can ${p.verb} ${article} ${p.one}`
  if (p.from?.length) s += ` while it is ${either(p.from)}`
  if (p.criteria != null) s += `, for ${p.many} where ${describe(p.criteria, fields)}`
  if (p.reason === 'required') s += '; a reason is required'
  else if (p.reason === 'optional') s += '; a reason may be given'
  for (const t of p.then ?? []) s += `; ${t}`
  return `${s.replace(/\.+$/, '')}.`
}
