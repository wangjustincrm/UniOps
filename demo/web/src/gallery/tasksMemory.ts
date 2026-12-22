import { addDays, todayDate } from '@uniops/base-ui'
import type { ListMeta, Page, Task, TasksClient } from '@uniops/base-ui'

// My tasks and All tasks in memory (MyTasksPage, AllTasksPage), as uniops_base/tasks gives them.

const pause = () => new Promise<void>((res) => setTimeout(res, 120))
const day = (days: number) => addDays(todayDate(), days)
const now = () => `${todayDate()}T12:00:00Z`  // a moment today: enough for the gallery
const base = {
  detail: null, record_type: 'contacts.contact', assignee_user_id: null, assignee_role_id: null, assignee_active: true,
  state: 'open', priority: 'normal', closed_at: null, closed_by_name: null, close_reason: null, created_at: '2026-12-20T14:00:00Z',
  version: 1, can_done: false,
} as const
const NO_OWNER = { kind: 'contacts.no_owner', kind_label: 'Contact without an owner', title: 'Give this contact an owner',
  ends: 'Closes by itself when the contact has an owner', done_by: 'code' } as const
const ARCHIVED = { kind: 'notify.contacts.contact.archived', kind_label: 'Contact archived', ends: null, done_by: 'person' } as const

let tasks: Task[] = [
  { ...base, ...NO_OWNER, id: 1, record_id: '40', record: { type: 'contacts.contact', type_label: 'Contact', key: '40', title: 'Harbour Dairy', open: true },
    assignee_role_id: 1, assignee: 'Contacts manager', due_on: day(-2) },
  { ...base, ...ARCHIVED, id: 2, title: 'Contact 41 was archived', record_id: '41', record: { type: 'contacts.contact', type_label: 'Contact', key: '41', title: '#41', open: false },
    assignee_user_id: 'u-me', assignee: 'Gallery User', due_on: day(0), priority: 'urgent', can_done: true },
  { ...base, ...NO_OWNER, id: 3, record_id: '44', record: { type: 'contacts.contact', type_label: 'Contact', key: '44', title: 'Maple Foods', open: true },
    assignee_role_id: 1, assignee: 'Contacts manager', due_on: day(3) },
  { ...base, ...ARCHIVED, id: 4, title: 'Contact 38 was archived', record_id: '38', record: { type: 'contacts.contact', type_label: 'Contact', key: '38', title: 'North Farms', open: true },
    assignee_user_id: 'u-lee', assignee: 'Lee Martin', assignee_active: false, due_on: null, can_done: true },
  { ...base, ...NO_OWNER, id: 5, record_id: '12', record: { type: 'contacts.contact', type_label: 'Contact', key: '12', title: 'Bay Cheese', open: true },
    assignee_role_id: 1, assignee: 'Contacts manager', due_on: day(-5), state: 'dismissed', closed_at: '2026-12-21T09:30:00Z',
    closed_by_name: 'Dana Clarke', close_reason: 'A test contact: it is deleted next week' },
]
const META = { version: 1, searchable: true, default_sort: ['due_on'], fields: [], views: [
  { key: 'open', name: 'Open', state: { version: 1 } }, { key: 'all', name: 'All', state: { version: 1 } }] } as unknown as ListMeta
const mine = (t: Task) => t.assignee_user_id === 'u-me' || t.assignee_role_id === 1 || (t.assignee_user_id === null && t.assignee_role_id === null)
const change = async (id: number, version: number, edit: Partial<Task>): Promise<Task> => {
  await pause()
  const t = tasks.find((x) => x.id === id)
  if (!t || t.version !== version) throw Object.assign(new Error('stale'), { body: { error: { code: 'entity.stale', message: 'stale', details: {} } } })
  const next = { ...t, ...edit, version: t.version + 1 }
  tasks = tasks.map((x) => (x.id === id ? next : x))
  return next
}

/** One task as it stands now (the TaskRecord sample). */
export const galleryTasksSample = (id: number): Task | undefined => tasks.find((t) => t.id === id)

export const galleryTasks: TasksClient = {
  mine: async () => { await pause(); return { open: tasks.filter((t) => t.state === 'open' && mine(t)), closed: tasks.filter((t) => t.state !== 'open' && mine(t)), truncated: false } },
  count: async () => ({ overdue: tasks.filter((t) => t.state === 'open' && mine(t) && t.due_on && t.due_on < todayDate()).length,
    today: tasks.filter((t) => t.state === 'open' && mine(t) && t.due_on === todayDate()).length }),
  done: (id, version) => change(id, version, { state: 'done', closed_at: now(), closed_by_name: 'Gallery User', can_done: false }),
  all: {
    basePath: '/gallery/tasks', meta: async () => META,
    list: async () => { await pause(); return { items: tasks, total: tasks.length } as unknown as Page<Task> },
    count: async () => ({ total: tasks.length }),
    get: async (id) => tasks.find((t) => t.id === id)!,
  },
  reassign: (id, to, version) => change(id, version, to.user_id
    ? { assignee_user_id: to.user_id, assignee_role_id: null, assignee: to.user_id === 'u-dana' ? 'Dana Clarke' : 'Sam Patel', assignee_active: true }
    : { assignee_user_id: null, assignee_role_id: to.role_id ?? null, assignee: 'Contacts manager', assignee_active: true }),
  changeDue: (id, due_on, version) => change(id, version, { due_on }),
  dismiss: (id, reason, version) => change(id, version, { state: 'dismissed', close_reason: reason, closed_by_name: 'Gallery User', closed_at: now() }),
  assignees: async (q) => ({ people: [{ value: 'u-dana', label: 'Dana Clarke' }, { value: 'u-sam', label: 'Sam Patel' }].filter((p) => p.label.toLowerCase().includes(q.toLowerCase())),
    roles: [{ value: '1', label: 'Contacts manager' }] }),
  history: async () => [],
}
