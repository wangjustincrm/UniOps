import { useCallback, useMemo, useState } from 'react'
import type { ColumnDef } from '@tanstack/react-table'
import { CalendarClock, UserRoundPen, XCircle } from 'lucide-react'
import { z } from 'zod'
import { FormDialog } from '../patterns/FormDialog'
import { ListPage } from '../patterns/ListPage'
import { historyValues, RecordHistory } from '../patterns/RecordHistory'
import { RecordSheet } from '../patterns/RecordSheet'
import { RowActions } from '../patterns/RowActions'
import { SchemaForm, type FieldSpec } from '../patterns/SchemaForm'
import { useLookup } from '../patterns/useRecord'
import { columnsOf } from '../primitives/columns'
import { todayDate } from '../primitives/dateValues'
import { DetailList, type DetailItem } from '../primitives/DetailList'
import { formatDate, formatDateTime } from '../primitives/format'
import { Icon } from '../primitives/Icon'
import { Stack } from '../primitives/Layout'
import { StatusBadge } from '../primitives/StatusBadge'
import { Text } from '../primitives/Text'
import type { Task, TasksClient } from './client'
import { dueGroup, dueText } from './due'
import { MY_TASKS_KEY, TaskRecord } from './MyTasksPage'
import { Mark } from '../primitives/Mark'
import { mark } from '../primitives/markDef'

export const TASKS_READ = 'tasks.read'
export const TASKS_MANAGE = 'tasks.manage'
const STATE = { open: { label: 'Open', variant: 'info' }, done: { label: 'Done', variant: 'success' }, dismissed: { label: 'Dismissed', variant: 'neutral' } } as const
const ERRORS: Record<string, string> = {
  'tasks.not_open': 'This task is already closed.',
  'tasks.one_assignee': 'Give it to one person or one role.',
  'tasks.inactive_assignee': 'Choose an active person or role.',
  'entity.stale': 'This task was changed meanwhile: close this and try again.',
}

const INACTIVE = mark('Assigned to someone inactive', { field: 'assignee_inactive', op: 'eq', value: 'true' })
const URGENT = mark('Urgent', { field: 'priority', op: 'eq', value: 'urgent' })

function Assignee({ task }: { task: Task }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Text wrap="words">{task.assignee_role_id !== null ? `Role: ${task.assignee}` : task.assignee || '—'}</Text>
      {!task.assignee_active && task.state === 'open' && <Mark of={INACTIVE} tone="warning">Inactive</Mark>}
    </span>
  )
}

function Due({ task }: { task: Task }) {
  if (!task.due_on) return <Text tone="muted">—</Text>
  const late = task.state === 'open' && dueGroup(task.due_on, todayDate()) === 'overdue'
  return <Text tone={late ? 'dangerStrong' : 'default'} title={task.state === 'open' ? dueText(task.due_on, todayDate()) : undefined}>{formatDate(task.due_on)}</Text>
}

const c = columnsOf<Task>()
const columns: ColumnDef<Task, unknown>[] = [
  { accessorKey: 'title', header: 'Task', meta: { marks: [URGENT] }, cell: ({ row: { original: t } }) => (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Text wrap="clamp2">{t.title}</Text>{t.priority === 'urgent' && <Mark of={URGENT} tone="danger">Urgent</Mark>}
    </span>) },
  { accessorKey: 'record_id', header: 'Record', enableSorting: false, cell: ({ row }) => <TaskRecord task={row.original} /> },
  { accessorKey: 'kind', header: 'Kind', cell: ({ row }) => <Text wrap="clamp2">{row.original.kind_label}</Text> },
  { accessorKey: 'assignee_user_id', header: 'Assigned to', enableSorting: false, cell: ({ row }) => <Assignee task={row.original} /> },
  // Assigned to has no search of its own (its keys are not shown): its Inactive mark is offered in State's
  { accessorKey: 'state', header: 'State', meta: { card: 'badge', marks: [INACTIVE] }, cell: ({ row }) => <StatusBadge status={row.original.state} map={STATE} /> },
  { accessorKey: 'due_on', header: 'Due', cell: ({ row }) => <Due task={row.original} /> },
  c.datetime('created_at', 'Opened'),
]

type Acting = { task: Task; what: 'reassign' | 'due' | 'dismiss' }

function TaskSheet({ task, client }: { task: Task; client: TasksClient }) {
  const facts: DetailItem[] = [
    ['Record', <TaskRecord key="r" task={task} />], ['Kind', task.kind_label], ['Assigned to', <Assignee key="a" task={task} />],
    ['Due', task.due_on ? formatDate(task.due_on) : 'No due date'], ['Priority', task.priority === 'urgent' ? 'Urgent' : 'Normal'],
    ...(task.done_by === 'code' && task.ends ? [['How it ends', task.ends] satisfies DetailItem] : []),
    ...(task.state !== 'open' ? [['Closed', `${task.closed_at ? formatDateTime(task.closed_at) : ''}${task.closed_by_name ? ` by ${task.closed_by_name}` : ' (fixed: by itself)'}`] satisfies DetailItem] : []),
    ...(task.close_reason ? [['Why dismissed', task.close_reason] satisfies DetailItem] : []),
  ]
  return (
    <RecordSheet title={task.title} copyTitle={false} subtitle={task.kind_label}
      badges={<StatusBadge status={task.state} map={STATE} />}
      tabs={[
        { id: 'task', label: 'Task', render: () => <Stack gap={4}>{task.detail && <Text as="p" size="sm">{task.detail}</Text>}<DetailList items={facts} /></Stack> },
        { id: 'history', label: 'History', render: () => <RecordHistory resource={{ basePath: client.all.basePath, history: client.history }} id={task.id} version={task.version} values={historyValues({ maps: { state: STATE } })} /> },
      ]} />
  )
}

function ActDialog({ acting, client, onClose }: { acting: Acting; client: TasksClient; onClose: () => void }) {
  const { task, what } = acting
  const people = useLookup(['tasks-assignees', ''], () => client.assignees(''), { enabled: what === 'reassign' })
  const find = useCallback(async (q: string) => (await client.assignees(q)).people, [client])
  const roles = useMemo(() => people.data?.roles ?? [], [people.data])
  const form = useMemo((): { title: string; fields: FieldSpec[]; schema: z.ZodType<Record<string, unknown>, Record<string, unknown>>; defaults: Record<string, unknown>; submit: (v: Record<string, unknown>) => Promise<unknown>; label: string } => {
    if (what === 'reassign') return {
      title: 'Reassign', label: 'Reassign',
      fields: [
        { name: 'to', label: 'Give it to', type: 'segmented', options: [{ value: 'person', label: 'A person' }, { value: 'role', label: 'A role' }] },
        { name: 'user_id', label: 'Person', type: 'reference', loadOptions: find, placeholder: 'Type a name…', showWhen: (v) => v.to === 'person', required: true },
        { name: 'role_id', label: 'Role', type: 'select', options: roles, showWhen: (v) => v.to === 'role', required: true,
          hint: 'Everyone with the role sees it in My tasks; any one of them does it.' },
      ],
      schema: z.object({ to: z.enum(['person', 'role']), user_id: z.string().nullish(), role_id: z.string().nullish() })
        .refine((v) => (v.to === 'person' ? !!v.user_id : !!v.role_id), { message: 'Choose who gets it', path: ['user_id'] }) as never,
      defaults: { to: task.assignee_role_id !== null ? 'role' : 'person', user_id: null, role_id: task.assignee_role_id !== null ? String(task.assignee_role_id) : null },
      submit: (v) => client.reassign(task.id, v.to === 'person' ? { user_id: String(v.user_id) } : { role_id: Number(v.role_id) }, task.version),
    }
    if (what === 'due') return {
      title: 'Change due date', label: 'Save',
      fields: [{ name: 'due_on', label: 'Due', type: 'date', hint: 'Empty: no due date.' }],
      schema: z.object({ due_on: z.string().nullish() }) as never,
      defaults: { due_on: task.due_on },
      submit: (v) => client.changeDue(task.id, (v.due_on as string | null | undefined) || null, task.version),
    }
    return {
      title: 'Dismiss', label: 'Dismiss',
      fields: [{ name: 'reason', label: 'Reason', type: 'textarea', required: true,
        hint: 'Why it is not a problem: kept with the task and shown to whoever had it. A problem the system finds again opens a new task.' }],
      schema: z.object({ reason: z.string().trim().min(1, 'Enter a reason').max(300) }) as never,
      defaults: { reason: '' },
      submit: (v) => client.dismiss(task.id, String(v.reason), task.version),
    }
  }, [what, task, client, find, roles])
  return (
    <FormDialog open onOpenChange={(o) => { if (!o) onClose() }} title={`${form.title}: ${task.title}`}>
      <SchemaForm schema={form.schema} fields={form.fields} defaultValues={form.defaults} submitLabel={form.label} errorMessages={ERRORS}
        onSubmit={async (v) => { await form.submit(v) }} onCancel={onClose} after={onClose}
        done={what === 'dismiss' ? 'Task dismissed' : what === 'due' ? 'Due date changed' : 'Task reassigned'}
        invalidates={[[...MY_TASKS_KEY]]} />
    </FormDialog>
  )
}

/** All tasks (`tasks.read`): everyone's tasks as the person's data access allows; who manages tasks (`tasks.manage`)
 *  reassigns one, changes its due date or dismisses it with a reason. */
export function AllTasksPage({ client }: { client: TasksClient }) {
  const [acting, setActing] = useState<Acting | null>(null)
  const closed = 'This task is closed.'
  return (
    <>
      <ListPage<Task> resource={client.all} title="All tasks" columns={columns} help="tasks.all" errorMessages={ERRORS}
        emptyTitle="No tasks here" emptyText="Tasks are opened by the system when a record has a problem, and by notification rules."
        renderDetail={(t) => <TaskSheet task={t} client={client} />}
        rowActions={(t) => <RowActions actions={[
          { key: 'reassign', label: 'Reassign', icon: <Icon icon={UserRoundPen} />, permission: TASKS_MANAGE, disabled: t.state !== 'open', disabledReason: closed, onAction: () => setActing({ task: t, what: 'reassign' }) },
          { key: 'due', label: 'Change due date', icon: <Icon icon={CalendarClock} />, permission: TASKS_MANAGE, disabled: t.state !== 'open', disabledReason: closed, onAction: () => setActing({ task: t, what: 'due' }) },
          { key: 'dismiss', label: 'Dismiss', icon: <Icon icon={XCircle} />, permission: TASKS_MANAGE, disabled: t.state !== 'open', disabledReason: closed, onAction: () => setActing({ task: t, what: 'dismiss' }) },
        ]} />} />
      {acting && <ActDialog acting={acting} client={client} onClose={() => setActing(null)} />}
    </>
  )
}
