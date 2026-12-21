// The base's notification rules and history (uniops_base/notifications) over a module's HttpClient.
import type { ListResource } from '../../patterns/ListPage'
import { createResourceClient, type HttpClient, type ResourceClient } from '../../resource/ResourceClient'

/** Someone a rule names: a user, a role, or a person of the record ("Owner", "Owner's managers"). `active`: still counts. */
export interface NotificationRecipient { kind: 'user' | 'role' | 'record'; id: string; label: string; active: boolean }

export type NotificationOutcome = 'QUEUED' | 'SENT' | 'FAILED' | 'SUPPRESSED' | 'NO_RECIPIENT' | 'UNCONFIRMED'

export interface NotificationRule {
  id: number
  event: string
  event_label: string
  /** Its event is still declared: a rule of one that is not does nothing. */
  offered: boolean
  name: string
  channel: string
  /** External addresses, masked: shown whole by a reveal, for who may manage rules. */
  external: string | null
  recipients: NotificationRecipient[]
  /** The rule in words, as the server says it. */
  sentence: string
  active: boolean
  version: number
  last_test_at: string | null
  last_test_status: NotificationOutcome | null
  last_test_detail: string | null
}

export interface NotificationRow {
  id: number
  at: string
  event: string
  event_label: string
  rule_name: string | null
  record_type: string
  record_id: string | null
  subject: string | null
  /** The users told, by name; never an address. */
  people: string | null
  external: string | null
  test: boolean
  outcome: NotificationOutcome
  detail: string | null
  attempts: number
  sent_at: string | null
}

export interface NotificationEventOption { key: string; label: string; kind: string; happens: string; record: NotificationRecipient[] }
export interface NotificationOptions { events: NotificationEventOption[]; roles: { id: number; label: string }[]; channels: string[] }

/** What the form holds: every choice as text. */
export interface NotificationRuleForm {
  event: string; name: string; users: string[]; roles: string[]; record: string[]; external: string | null; active?: boolean
}

export interface NotificationClient {
  rules: ResourceClient<NotificationRule, NotificationRuleForm, NotificationRuleForm>
  history: ListResource<NotificationRow>
  options: () => Promise<NotificationOptions>
  /** The active people with an e-mail address whose name contains `q`, the first 50 (needs notifications.rules.manage). */
  people: (q: string) => Promise<{ user_id: string; name: string }[]>
  /** The rule's mail with sample values, to the person asking only. */
  test: (id: number) => Promise<void>
}

/** The form's values as the server takes them: role ids as numbers, an emptied choice as an empty list. */
function payload(v: Partial<NotificationRuleForm>): Record<string, unknown> {
  const out: Record<string, unknown> = { ...v }
  for (const k of ['users', 'roles', 'record'] as const) if (k in out) out[k] = out[k] ?? []
  if ('roles' in out) out.roles = (out.roles as string[]).map(Number)
  return out
}

export function createNotificationClient(http: HttpClient, rulesPath = '/notification-rules', historyPath = '/notifications'): NotificationClient {
  const raw = createResourceClient<NotificationRule, Record<string, unknown>>(http, rulesPath)
  const history = createResourceClient<NotificationRow, never>(http, historyPath)
  return {
    rules: { ...raw, create: (data) => raw.create(payload(data)), update: (id, data, version) => raw.update(id, payload(data), version) },
    history: { basePath: history.basePath, meta: history.meta, list: history.list, count: history.count },
    options: () => http.get<NotificationOptions>(`${rulesPath}/options`),
    people: (q) => http.get<{ user_id: string; name: string }[]>(`${rulesPath}/people?q=${encodeURIComponent(q)}`),
    test: (id) => http.post<void>(`${rulesPath}/${id}/test`),
  }
}
