import { useId } from 'react'
import { Mail } from 'lucide-react'
import { Textarea } from '../../primitives/FieldInputs'
import { Icon } from '../../primitives/Icon'
import { Stack } from '../../primitives/Layout'
import { MultiChoice } from '../../primitives/MultiChoice'
import { FormField } from '../../primitives/shell'
import { Text } from '../../primitives/Text'
import type { StepActionKind } from '../flow/stepWords'
import { whoOf, type EmailWho } from './emailStep'
import { tellWords } from './tell'

export interface Choice { value: string; label: string }
/** Whom a rule may name: what is offered, with the names of whom it already has. */
export interface EmailChoices {
  users: Choice[]; roles: Choice[]; record: Choice[]
  find: (q: string) => Promise<Choice[]>
  /** A person found by typing, by name. */
  nameOf: (id: string) => string | undefined
}

/** Said where one chooses whom to tell: naming someone here shows them what the mail says. */
/** A rule, or an e-mail step, that tells nobody: refused with these words. */
export const NOBODY = 'Say who is told: at least one person, role or address.'
export const ANYONE = 'Everyone named here gets the mail, whether or not they may open the record.'

const and = (items: string[]) => (items.length <= 2 ? items.join(' and ') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`)

/** "Send e-mail", the one kind of action so far, for the step builder: who is told, and the form that says it. */
export function emailKind(c: EmailChoices): StepActionKind {
  const said = (from: Choice[], ids: string[]) => ids.map((x) => from.find((o) => o.value === x)?.label ?? c.nameOf(x) ?? '…')
  const who = (config: Record<string, unknown>) => whoOf({ config })
  return {
    key: 'email', label: 'Send e-mail', icon: <Icon icon={Mail} />,
    help: 'Sends the event\'s mail once the change is saved. A person an earlier step told is not told again.',
    first: { users: [], roles: [], record: [], external: null },
    describe: (config) => {
      const w = who(config)
      return `to ${and(tellWords({ users: said(c.users, w.users), roles: said(c.roles, w.roles), record: said(c.record, w.record), external: w.external })) || 'nobody'}`
    },
    problem: (config) => {
      const w = who(config)
      return w.users.length || w.roles.length || w.record.length || w.external?.trim() ? null : NOBODY
    },
    editor: ({ config, onChange }) => <EmailEditor choices={c} who={who(config)}
      onChange={(w) => onChange({ ...w, roles: w.roles.map(Number), external: w.external || null })} />,
  }
}

function EmailEditor({ choices: c, who, onChange }: { choices: EmailChoices; who: EmailWho; onChange: (who: EmailWho) => void }) {
  const id = useId()
  const hidden = who.external?.includes('•')
  const pick = (key: 'users' | 'roles' | 'record', label: string, more: { options: Choice[]; loadOptions?: EmailChoices['find']; placeholder?: string }) => (
    <FormField label={label}><MultiChoice label={label} values={who[key]} onChange={(v) => onChange({ ...who, [key]: v })} {...more} /></FormField>
  )
  return (
    <Stack gap={4}>
      <Text as="p" size="sm">{ANYONE}</Text>
      {pick('users', 'People', { options: c.users, loadOptions: c.find, placeholder: 'Type a name…' })}
      {pick('roles', 'Everyone with the role', { options: c.roles })}
      {c.record.length > 0 && pick('record', 'From the record', { options: c.record })}
      <FormField label="External addresses" htmlFor={id}
        hint={hidden ? 'A hidden address (•••) stays as it is unless you change it.' : 'E-mail addresses, separated by commas. Each gets a mail of its own.'}>
        <Textarea id={id} rows={3} maxLength={4000} value={who.external ?? ''} onChange={(e) => onChange({ ...who, external: e.target.value })} />
      </FormField>
    </Stack>
  )
}
