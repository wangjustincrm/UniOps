// The base's notification rules and history (uniops_base/notifications) over a module's HttpClient.
import type { ListResource } from '../../patterns/ListPage'
import { createResourceClient, type HttpClient, type ResourceClient } from '../../resource/ResourceClient'
import type { RuleFieldInfo } from '../../identity/client'
import type { StepNode } from '../flow/stepModel'
import { emailStep, type EmailWho } from './emailStep'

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
  /** What it does (components.md §8). The external addresses in it are masked: shown whole by a reveal, for who may
   *  manage rules. */
  steps: StepNode | null
  /** What its checks ask about, with the names of the values they use. */
  fields: RuleFieldInfo[]
  /** Everyone its steps name, for their labels. */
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
  /** EMAIL: a mail; TASK: a task the rule opened (`people`: whom it is for). */
  channel: 'EMAIL' | 'TASK'
  /** The rule's step that made it: its number in reading order, as it was then. */
  step: number | null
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

export interface NotificationEventOption { key: string; label: string; kind: string; happens: string; record: NotificationRecipient[]
  record_type: string
  /** What a check may ask about, for who may change rules. */
  fields: RuleFieldInfo[] }
export interface NotificationOptions { events: NotificationEventOption[]; roles: { id: number; label: string }[]; actions: { key: string; label: string }[] }

/** One step a record passes: a check's answer (null: it names something gone) and the lines that decided, or whom an
 *  action would tell. */
export interface NotificationTryStep {
  node: string; step: number; kind: 'check' | 'action'; result: boolean | null; lines: string[]
  action: string | null; people: string[]; external: number; note: string | null
}
export interface NotificationTry { record: string; told: boolean; summary: string; path: NotificationTryStep[] }

/** A record Try offers: its name, and what tells it from another of the same name. */
export interface NotificationTryRecord { id: string; name: string; hint: string | null }

/** What New holds: a rule starts with one e-mail step; the rest is the step builder's. Every choice as text. */
export interface NotificationRuleForm extends EmailWho { event: string; name: string }
export interface NotificationRuleChange { name?: string; active?: boolean; steps?: StepNode | null }

export interface NotificationClient {
  rules: ResourceClient<NotificationRule, NotificationRuleForm, NotificationRuleChange>
  history: ListResource<NotificationRow>
  options: () => Promise<NotificationOptions>
  /** The active people with an e-mail address whose name contains `q`, the first 50 (needs notifications.rules.manage). */
  people: (q: string) => Promise<{ user_id: string; name: string }[]>
  /** The rule's mail with sample values, to the person asking only. */
  test: (id: number) => Promise<void>
  /** Which way a real record would go now, and who would be told: nothing is sent or written. A record this person may
   *  not read is not found. */
  tryRule: (id: number, record: string) => Promise<NotificationTry>
  /** The records this person may read whose name contains `q` (or whose number it is), the first 20. `by_name` false:
   *  this kind of record has no name to search, or it is hidden from this person. */
  tryRecords: (id: number, q: string) => Promise<{ by_name: boolean; items: NotificationTryRecord[] }>
}

export function createNotificationClient(http: HttpClient, rulesPath = '/notification-rules', historyPath = '/notifications'): NotificationClient {
  const raw = createResourceClient<NotificationRule, Record<string, unknown>>(http, rulesPath)
  const history = createResourceClient<NotificationRow, never>(http, historyPath)
  return {
    rules: {
      ...raw,
      create: ({ users, roles, record, external, ...rest }) => raw.create({ ...rest, steps: emailStep({ users, roles, record, external }) }),
      // "s1: a@x.ca", a line for each step: the addresses alone
      reveal: async (id, path) => {
        const r = await raw.reveal(id, path)
        return { ...r, value: String(r.value ?? '').split('\n').map((l) => l.replace(/^[\w-]+: /, '')).join(', ') }
      },
    },
    history: { basePath: history.basePath, meta: history.meta, list: history.list, count: history.count },
    options: () => http.get<NotificationOptions>(`${rulesPath}/options`),
    people: (q) => http.get<{ user_id: string; name: string }[]>(`${rulesPath}/people?q=${encodeURIComponent(q)}`),
    test: (id) => http.post<void>(`${rulesPath}/${id}/test`),
    tryRule: (id, record) => http.get<NotificationTry>(`${rulesPath}/${id}/try?record=${encodeURIComponent(record)}`),
    tryRecords: (id, q) => http.get<{ by_name: boolean; items: NotificationTryRecord[] }>(`${rulesPath}/${id}/records?q=${encodeURIComponent(q)}`),
  }
}
