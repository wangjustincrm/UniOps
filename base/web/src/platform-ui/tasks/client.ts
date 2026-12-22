// The base's tasks (uniops_base/tasks) over a module's HttpClient: My tasks for everyone, All tasks for tasks.read.
import type { ListResource } from '../patterns/ListPage'
import { createResourceClient, type AuditEntry, type HttpClient } from '../resource/ResourceClient'

export type TaskState = 'open' | 'done' | 'dismissed'

/** The record a task is about, named for the person reading: its name, or "#key" when they may not open it. */
export interface TaskRecordRef { type: string; type_label: string; key: string; title: string; open: boolean }

export interface Task {
  id: number
  kind: string
  kind_label: string
  /** The kind's words (or a rule's subject line): never a value of the record. */
  title: string
  detail: string | null
  /** How a task the code closes ends: "Closes by itself when the contact has an owner". */
  ends: string | null
  done_by: 'code' | 'person'
  record_type: string
  record_id: string
  record: TaskRecordRef | null
  assignee_user_id: string | null
  assignee_role_id: number | null
  /** The person's name or the role's label. */
  assignee: string
  assignee_active: boolean
  state: TaskState
  /** "YYYY-MM-DD": a day, never through `new Date`. */
  due_on: string | null
  priority: 'normal' | 'urgent'
  closed_at: string | null
  closed_by_name: string | null
  close_reason: string | null
  created_at: string
  version: number
  /** My tasks: the signed-in person may mark it Done. */
  can_done: boolean
}

export interface MyTasks { open: Task[]; closed: Task[]; truncated: boolean }
/** The signed-in person's own: never a number about anyone else's tasks. */
export interface MyTaskCount { overdue: number; today: number }

export interface TasksClient {
  mine: () => Promise<MyTasks>
  count: () => Promise<MyTaskCount>
  done: (id: number, version: number) => Promise<Task>
  /** All tasks (tasks.read): a list like any other. */
  all: ListResource<Task> & { get: (id: number) => Promise<Task> }
  reassign: (id: number, to: { user_id?: string; role_id?: number }, version: number) => Promise<Task>
  changeDue: (id: number, due_on: string | null, version: number) => Promise<Task>
  dismiss: (id: number, reason: string, version: number) => Promise<Task>
  /** Whom a task may be given to (tasks.manage): active people whose name has `q`, and every active role. */
  assignees: (q: string) => Promise<{ people: { value: string; label: string }[]; roles: { value: string; label: string }[] }>
  /** A task's audit history: who reassigned, changed or closed it. */
  history: (id: number) => Promise<AuditEntry[]>
}

export function createTasksClient(http: HttpClient, minePath = '/my-tasks', allPath = '/tasks'): TasksClient {
  const all = createResourceClient<Task, never>(http, allPath)
  return {
    mine: () => http.get<MyTasks>(minePath),
    count: () => http.get<MyTaskCount>(`${minePath}/count`),
    done: (id, version) => http.post<Task>(`${minePath}/${id}/done`, { version }),
    all: { basePath: all.basePath, meta: all.meta, list: all.list, count: all.count, get: all.get },
    reassign: (id, to, version) => http.post<Task>(`${allPath}/${id}/reassign`, { ...to, version }),
    changeDue: (id, due_on, version) => http.post<Task>(`${allPath}/${id}/due`, { due_on, version }),
    dismiss: (id, reason, version) => http.post<Task>(`${allPath}/${id}/dismiss`, { reason, version }),
    assignees: (q) => http.get(`${allPath}/assignees?q=${encodeURIComponent(q)}`),
    history: all.history,
  }
}

export const MY_TASK_COUNT_KEY = ['my-tasks', 'count'] as const
