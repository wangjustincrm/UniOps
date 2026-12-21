import { walk, type ActionNode, type StepNode } from '../flow/stepModel'

/** Whom an e-mail step tells: the user's and the role's ids, the record's people, addresses separated by commas (masked
 *  as they are read; a mask given back keeps the address it stands for). */
export interface EmailWho { users: string[]; roles: string[]; record: string[]; external: string | null }

export const isEmail = (n: StepNode): n is ActionNode => n.kind === 'action' && n.action === 'email'

/** An e-mail step as the server takes it: role ids as numbers. */
export const emailStep = (who: Partial<EmailWho>, id = 's1'): ActionNode => ({
  id, kind: 'action', action: 'email', next: null,
  config: { users: who.users ?? [], roles: (who.roles ?? []).map(Number), record: who.record ?? [], external: who.external || null },
})

/** An e-mail step's people, as a form holds them. */
export function whoOf(n: ActionNode): EmailWho {
  const c = n.config as Partial<{ users: string[]; roles: number[]; record: string[]; external: string | null }>
  return { users: c.users ?? [], roles: (c.roles ?? []).map(String), record: c.record ?? [], external: c.external ?? null }
}

/** The rule's one e-mail step, when that is all it does: what the short form can write. */
export const onlyEmail = (steps: StepNode | null): ActionNode | null => (steps && isEmail(steps) && !steps.next ? steps : null)

/** Every external address of the rule, masked. */
export const externalsOf = (steps: StepNode | null): string | null =>
  walk(steps).flatMap(({ node }) => (isEmail(node) && node.config.external ? [String(node.config.external)] : [])).join(', ') || null
