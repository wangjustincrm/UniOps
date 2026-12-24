import { useId, useState } from 'react'
import { ListTodo } from 'lucide-react'
import { Autocomplete } from '../../primitives/Autocomplete'
import { Checkbox } from '../../primitives/Checkbox'
import { NumberInput } from '../../primitives/FieldInputs'
import { Icon } from '../../primitives/Icon'
import { Stack } from '../../primitives/Layout'
import { RadioList } from '../../primitives/RadioList'
import { Select } from '../../primitives/Select'
import { FormField } from '../../primitives/shell'
import { Text } from '../../primitives/Text'
import type { StepActionKind } from '../flow/stepWords'
import type { EmailChoices } from './emailKind'

/** A task goes to one: a person, everyone with a role (any of them does it), or a person the record names. */
export type TaskTo = 'users' | 'roles' | 'record'
export interface TaskConfig { users: string[]; roles: number[]; record: string[]; due_days: number | null; urgent: boolean }

export const TASK_NOBODY = 'Say who gets the task: a person, a role, or a person from the record.'
const MANAGERS = ':managers'

export function taskOf(config: Record<string, unknown>): TaskConfig {
  const c = config as Partial<TaskConfig>
  return { users: c.users ?? [], roles: (c.roles ?? []).map(Number), record: c.record ?? [], due_days: c.due_days ?? null, urgent: c.urgent ?? false }
}

const toOf = (t: TaskConfig): TaskTo | null => (t.users.length ? 'users' : t.roles.length ? 'roles' : t.record.length ? 'record' : null)
const lower = (s: string) => s.slice(0, 1).toLowerCase() + s.slice(1)

/** The due date in words: "due today", "due in 3 days". */
export const dueWords = (days: number | null) => (days === null ? '' : days === 0 ? ', due today' : `, due in ${days} day${days === 1 ? '' : 's'}`)

/** "Open a task", for the step builder: for one person or role, with a due date in days. */
export function taskKind(c: EmailChoices): StepActionKind {
  const name = (t: TaskConfig): string | null => {
    const to = toOf(t)
    if (to === 'users') return c.users.find((o) => o.value === t.users[0])?.label ?? c.nameOf(t.users[0]) ?? '…'
    if (to === 'roles') return `everyone with the role ${c.roles.find((o) => o.value === String(t.roles[0]))?.label ?? '…'}`
    if (to === 'record') return `the record's ${lower(c.record.find((o) => o.value === t.record[0])?.label ?? '…')}`
    return null
  }
  return {
    key: 'task', label: 'Open a task', icon: <Icon icon={ListTodo} />,
    help: 'Puts a task in someone\'s My tasks once the change is saved. One task for each record and step: if it is still open, it is kept, not doubled. Its title is the event\'s subject line.',
    first: { users: [], roles: [], record: [], due_days: null, urgent: false },
    describe: (config) => {
      const t = taskOf(config)
      return `for ${name(t) ?? 'nobody'}${dueWords(t.due_days)}${t.urgent ? ', urgent' : ''}`
    },
    problem: (config) => (toOf(taskOf(config)) ? null : TASK_NOBODY),
    editor: ({ config, onChange }) => <TaskEditor choices={c} task={taskOf(config)} onChange={(t) => onChange({ ...t })} />,
  }
}

function TaskEditor({ choices: c, task, onChange }: { choices: EmailChoices; task: TaskConfig; onChange: (t: TaskConfig) => void }) {
  const id = useId()
  const to = toOf(task)
  const record = c.record.filter((o) => !o.value.endsWith(MANAGERS))  // a task goes to one person, not a unit's managers
  const one = (key: TaskTo, value: string | null) => onChange({
    ...task, users: key === 'users' && value ? [value] : [], roles: key === 'roles' && value ? [Number(value)] : [],
    record: key === 'record' && value ? [value] : [] })
  // the choice stays while its person or role is still to be picked
  const [chosen, setChosen] = useState<TaskTo>(to ?? 'users')
  const kind = to ?? chosen
  const setKind = (k: string) => { setChosen(k as TaskTo); if (k !== to) one(k as TaskTo, null) }
  return (
    <Stack gap={4}>
      <RadioList label="Who gets it" value={kind} onChange={setKind} options={[
        { value: 'users', label: 'A person', children: (
          <FormField label="Person" htmlFor={`${id}-u`}>
            <Autocomplete id={`${id}-u`} aria-label="Person" value={task.users[0] ?? null} onChange={(v) => one('users', v)}
              loadOptions={c.find} selectedLabel={task.users[0] ? c.nameOf(task.users[0]) : undefined} placeholder="Type a name…" emptyText="No active person has this name" />
          </FormField>) },
        { value: 'roles', label: 'Everyone with a role', note: 'It shows in My tasks of each of them; any one of them does it.', children: (
          <FormField label="Role" htmlFor={`${id}-r`}>
            <Select id={`${id}-r`} aria-label="Role" value={task.roles[0] !== undefined ? String(task.roles[0]) : null} onChange={(v) => one('roles', v)} options={c.roles} placeholder="Choose a role…" />
          </FormField>) },
        ...(record.length ? [{ value: 'record', label: 'A person from the record', children: (
          <FormField label="From the record" htmlFor={`${id}-x`}>
            <Select id={`${id}-x`} aria-label="From the record" value={task.record[0] ?? null} onChange={(v) => one('record', v)} options={record} placeholder="Choose…" />
          </FormField>) }] : []),
      ]} />
      <FormField label="Due in (days)" htmlFor={`${id}-d`} hint="Empty: no due date. 0: due the day it is opened.">
        <NumberInput id={`${id}-d`} min={0} max={365} step={1} inputMode="numeric" className="w-32" value={task.due_days ?? ''}
          onChange={(e) => onChange({ ...task, due_days: e.target.value === '' ? null : Math.max(0, Math.min(365, Math.trunc(Number(e.target.value)))) })} />
      </FormField>
      <Checkbox checked={task.urgent} onCheckedChange={(v) => onChange({ ...task, urgent: v })} label="Urgent" />
      <Text as="p" size="sm">Only the event's subject line is the task's title: nothing else of the record is written in it.</Text>
    </Stack>
  )
}
