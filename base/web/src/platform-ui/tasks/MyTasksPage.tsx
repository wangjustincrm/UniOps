import { Check } from 'lucide-react'
import { RefLink } from '../patterns/RefLink'
import { QueryState } from '../patterns/QueryState'
import { useAction } from '../patterns/useAction'
import { useLookup } from '../patterns/useRecord'
import { todayDate } from '../primitives/dateValues'
import { formatDate, formatDateTime } from '../primitives/format'
import { Icon } from '../primitives/Icon'
import { Stack } from '../primitives/Layout'
import { PageHeader } from '../primitives/PageHeader'
import { EmptyState } from '../primitives/States'
import { Badge, Button } from '../primitives/shell'
import { Tabs } from '../primitives/Tabs'
import { Text } from '../primitives/Text'
import { MY_TASK_COUNT_KEY, type MyTasks, type Task, type TasksClient } from './client'
import { DUE_GROUPS, dueGroup, dueText } from './due'

export const MY_TASKS_KEY = ['my-tasks', 'list'] as const
export const NOTHING_TO_DO = 'Nothing to do. Tasks come here when something needs you: a rule, or a problem with a record you look after.'
const ERRORS: Record<string, string> = {
  'tasks.not_open': 'This task is already closed.',
  'entity.stale': 'This task was changed meanwhile: the list is read again.',
}

/** The record a task is about: its name as a link for whoever may open it, else its number and why there is no link. */
export function TaskRecord({ task }: { task: Task }) {
  const r = task.record
  if (!r) return <Text size="sm" tone="muted">#{task.record_id}</Text>
  const label = `${r.type_label} ${r.title}`
  return r.open
    ? <Text size="sm"><RefLink record={{ type: r.type, key: r.key }}>{label}</RefLink></Text>
    : <Text size="sm" tone="muted" title="You cannot open this record: ask whoever assigned the task">{label}</Text>
}

function OpenTask({ task, today, client }: { task: Task; today: string; client: TasksClient }) {
  const done = useAction({ done: 'Marked done', errorMessages: ERRORS, invalidates: [[...MY_TASKS_KEY], [...MY_TASK_COUNT_KEY]] })
  const late = !!task.due_on && dueGroup(task.due_on, today) === 'overdue'
  return (
    <li className="flex flex-col gap-3 rounded-lg border border-neutral-200 bg-white p-3 sm:flex-row sm:items-start sm:justify-between">
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <Text weight="medium" tone="strong" wrap="words">{task.title}</Text>
          {task.priority === 'urgent' && <Badge variant="danger">Urgent</Badge>}
        </div>
        <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
          <TaskRecord task={task} />
          <Text size="sm" tone={late ? 'dangerStrong' : 'muted'} title={task.due_on ? formatDate(task.due_on) : undefined}>{dueText(task.due_on, today)}</Text>
          {task.assignee_role_id !== null && <Text size="sm" tone="muted">For: {task.assignee}</Text>}
          <Text size="sm" tone="faint">{task.kind_label}</Text>
        </div>
        {task.detail && <Text as="p" size="sm" tone="secondary" className="mt-1">{task.detail}</Text>}
        {task.done_by === 'code' && task.ends && <Text as="p" size="xs" tone="muted" className="mt-1">{task.ends}.</Text>}
      </div>
      {task.can_done && (
        <Button size="sm" variant="secondary" className="w-full shrink-0 sm:w-auto" disabled={done.pending}
          onClick={() => void done.run(() => client.done(task.id, task.version))}>
          <Icon icon={Check} />{done.pending ? 'Marking…' : 'Done'}
        </Button>
      )}
    </li>
  )
}

function closedWords(t: Task): string {
  if (t.state === 'dismissed') return `Dismissed${t.closed_by_name ? ` by ${t.closed_by_name}` : ''}${t.close_reason ? `: ${t.close_reason}` : ''}`
  return t.closed_by_name ? `Done by ${t.closed_by_name}` : 'Fixed: it closed by itself'
}

function ClosedTask({ task }: { task: Task }) {
  return (
    <li className="flex flex-col gap-1 rounded-lg border border-neutral-200 bg-white p-3">
      <Text weight="medium" tone="secondary" wrap="words">{task.title}</Text>
      <div className="flex flex-wrap gap-x-3 gap-y-1">
        <TaskRecord task={task} />
        <Text size="sm" tone="muted">{closedWords(task)}</Text>
        {task.closed_at && <Text size="sm" tone="faint">{formatDateTime(task.closed_at)}</Text>}
      </div>
    </li>
  )
}

function OpenList({ data, client }: { data: MyTasks; client: TasksClient }) {
  const today = todayDate()
  if (data.open.length === 0) return <EmptyState title="Nothing to do" description={NOTHING_TO_DO} />
  return (
    <Stack gap={4}>
      {data.truncated && <Text as="p" size="sm" tone="warning">Only the first {data.open.length} are shown: the earliest due.</Text>}
      {DUE_GROUPS.map((g) => {
        const rows = data.open.filter((t) => dueGroup(t.due_on, today) === g.key)
        if (!rows.length) return null
        return (
          <section key={g.key} aria-label={g.label}>
            <Text as="h2" size="sm" weight="semibold" tone="secondary" className="mb-2 block">{g.label} <Text tone="faint" nums>({rows.length})</Text></Text>
            <ul className="flex flex-col gap-2">{rows.map((t) => <OpenTask key={t.id} task={t} today={today} client={client} />)}</ul>
          </section>
        )
      })}
    </Stack>
  )
}

/** My tasks (docs/design/tasks.md §6): what the signed-in person is asked to do, theirs or their roles', grouped by
 *  when it is due; Done for a task a person closes, how it ends for one the system closes; what closed in the last
 *  30 days. Every signed-in person has it: no key. */
export function MyTasksPage({ client }: { client: TasksClient }) {
  const q = useLookup([...MY_TASKS_KEY], client.mine, { errors: 'inline', refetchInterval: 60_000 })
  return (
    <Stack gap={4}>
      <PageHeader title="My tasks" help="tasks.mine" />
      <QueryState q={q} errorMessages={ERRORS}>
        {(data) => (
          <Tabs ariaLabel="My tasks" defaultValue="open" items={[
            { value: 'open', label: 'Open', count: data.open.length, content: <OpenList data={data} client={client} /> },
            { value: 'closed', label: 'Recently closed', content: data.closed.length
              ? <ul className="flex flex-col gap-2">{data.closed.map((t) => <ClosedTask key={t.id} task={t} />)}</ul>
              : <EmptyState title="Nothing closed in the last 30 days" /> },
          ]} />
        )}
      </QueryState>
    </Stack>
  )
}
