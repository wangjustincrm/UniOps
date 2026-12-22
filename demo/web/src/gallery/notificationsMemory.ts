import { emailStep, emailWords, notificationSentence, whoOf } from '@uniops/base-ui'
import type { NotificationClient, NotificationRecipient, NotificationRow, NotificationRule, NotificationRuleChange, NotificationRuleForm, NotificationTryStep, SaidStep, StepNode } from '@uniops/base-ui'

// Notification rules and their history in memory (NotificationsPage), as uniops_base/notifications gives them.

const pause = () => new Promise<void>((res) => setTimeout(res, 120))
const PEOPLE = [{ user_id: 'u-dana', name: 'Dana Clarke' }, { user_id: 'u-lee', name: 'Lee Martin' }, { user_id: 'u-sam', name: 'Sam Patel' }]
const ROLES = [{ id: 1, label: 'Contacts manager' }, { id: 2, label: 'Security' }]
const RECORD: NotificationRecipient[] = [
  { kind: 'record', id: 'owner_id', label: 'Owner', active: true },
  { kind: 'record', id: 'owner_id:managers', label: "Owner's managers", active: true },
]
const FIELDS = [
  { name: 'company', label: 'Company', kind: 'text', tree: null, through: null, ops: ['eq', 'in', 'contains'], choices: [], variables: [] },
]
const EVENTS = [
  { key: 'contact.deactivated', label: 'Contact deactivated', kind: 'Contacts', happens: 'a contact is deactivated', record: RECORD, record_type: 'contacts.contact', fields: FIELDS },
  { key: 'import.failed', label: 'Import failed', kind: 'Imports', happens: 'an import fails', record: [], record_type: 'imports.run', fields: [] },
]

const who = (v: Partial<NotificationRuleForm>): NotificationRecipient[] => [
  ...(v.users ?? []).map((id) => ({ kind: 'user' as const, id, label: PEOPLE.find((p) => p.user_id === id)?.name ?? id, active: true })),
  ...(v.roles ?? []).map((id) => ({ kind: 'role' as const, id: String(id), label: ROLES.find((r) => String(r.id) === String(id))?.label ?? String(id), active: true })),
  ...(v.record ?? []).flatMap((id) => RECORD.filter((r) => r.id === id)),
]
type Bare = Omit<NotificationRule, 'sentence' | 'recipients' | 'fields'>
/** A rule with its words, as the server makes them. */
function said(r: Bare): NotificationRule {
  const all: NotificationRecipient[] = []
  const words = (n: StepNode | null): SaidStep | null => {
    if (!n) return null
    if (n.kind === 'check') return { criteria: n.criteria, then: words(n.then), otherwise: words(n.otherwise) }
    const w = whoOf(n)
    const told = who(w)
    all.push(...told)
    const count = w.external ? w.external.split(',').length : 0
    return { next: words(n.next), does: emailWords([...told.map((x) => (x.kind === 'role' ? `everyone with the role ${x.label}`
      : x.kind === 'record' ? `the record's ${x.label.toLowerCase()}` : x.label)), ...(count ? [`${count} external address${count === 1 ? '' : 'es'}`] : [])]) }
  }
  const steps = words(r.steps)
  const event = EVENTS.find((e) => e.key === r.event)
  const fields = event?.fields ?? []
  return { ...r, fields, recipients: all.filter((x, n) => all.findIndex((y) => y.kind === x.kind && y.id === x.id) === n),
    sentence: notificationSentence({ happens: event?.happens ?? r.event, steps }, fields) }
}

let rules: NotificationRule[] = [
  said({ id: 1, event: 'contact.deactivated', event_label: 'Contact deactivated', offered: true, name: 'Tell the owner',
    steps: { id: 's1', kind: 'check', criteria: { field: 'company', op: 'eq', value: 'Maple Foods' },
      then: emailStep({ users: ['u-dana'] }, 's2'), otherwise: emailStep({ record: ['owner_id', 'owner_id:managers'] }, 's3') }, active: true, version: 1, last_test_at: '2026-12-18T15:02:00Z', last_test_status: 'SENT', last_test_detail: null }),
  said({ id: 2, event: 'import.failed', event_label: 'Import failed', offered: true, name: 'Failed imports',
    steps: emailStep({ users: ['u-dana'], roles: ['1'], external: 'p•••@partner.example' }), active: true, version: 3, last_test_at: null, last_test_status: null, last_test_detail: null }),
]
const history: NotificationRow[] = [
  { id: 4, at: '2026-12-18T16:05:00Z', event: 'contact.deactivated', event_label: 'Contact deactivated', rule_name: 'Tell the owner', channel: 'EMAIL', step: 1, record_type: 'contacts.contact', record_id: null,
    subject: 'Contact deactivated: 480 more', people: 'Dana Clarke', external: null, test: false, outcome: 'SENT',
    detail: 'Stands for 480 more records: a rule sends at most 20 mails of their own for one change', attempts: 1, sent_at: '2026-12-18T16:05:02Z' },
  { id: 3, at: '2026-12-18T15:20:00Z', event: 'import.failed', event_label: 'Import failed', rule_name: 'Failed imports', channel: 'EMAIL', step: 1, record_type: 'imports.run', record_id: '12',
    subject: 'Import failed: contacts.csv', people: 'Dana Clarke, Lee Martin', external: 'p•••@partner.example', test: false, outcome: 'FAILED', detail: 'The mail server did not answer (3 tries)', attempts: 3, sent_at: null },
  { id: 2, at: '2026-12-18T15:02:00Z', event: 'contact.deactivated', event_label: 'Contact deactivated', rule_name: 'Tell the owner', channel: 'EMAIL', step: 1, record_type: 'contacts.contact', record_id: null,
    subject: '[Test] Contact deactivated: Maple Foods', people: 'Gallery User', external: null, test: true, outcome: 'SENT', detail: null, attempts: 1, sent_at: '2026-12-18T15:02:01Z' },
  { id: 1, at: '2026-12-17T19:41:00Z', event: 'contact.deactivated', event_label: 'Contact deactivated', rule_name: 'Tell the owner', channel: 'EMAIL', step: 1, record_type: 'contacts.contact', record_id: '40',
    subject: 'Contact deactivated: Harbour Dairy', people: null, external: null, test: false, outcome: 'NO_RECIPIENT', detail: 'Nobody on the rule is active with an e-mail address', attempts: 0, sent_at: null },
]

const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }],
  exports: [], groups: [], aggregates: [], actions: [] }
const notHere = () => Promise.reject(new Error('Not in the gallery'))
const change = async (id: number, next: (r: NotificationRule) => NotificationRule) => {
  await pause()
  rules = rules.map((r) => (r.id === id ? { ...next(r), version: r.version + 1 } : r))
  return rules.find((r) => r.id === id)!
}

/** The way a made-up contact goes: company names its record. */
const RECORDS = [
  { value: '7', label: 'Contact #7', name: 'Ali Smith', hint: 'Maple Foods' }, { value: '8', label: 'Contact #8', name: 'Ali Smith', hint: 'Harbour Dairy' },
  { value: '9', label: 'Contact #9', name: 'Mona Roy', hint: 'Maple Foods' }]
function tried(r: NotificationRule, record: string) {
  const found = RECORDS.find((x) => x.value === record)
  if (!found) throw { body: { error: { code: 'not_found', message: `Contact ${record} not found`, details: {} } } }
  const path: NotificationTryStep[] = []
  const told = new Set<string>()
  let n = r.steps
  const base = { result: null, lines: [], action: null, people: [], external: 0, note: null }
  for (let step = 1; n; step++) {
    if (n.kind === 'check') {
      const yes = 'value' in n.criteria && n.criteria.value === found.hint
      path.push({ ...base, node: n.id, step, kind: 'check', result: yes, lines: [`Company is “${found.hint}”`] })
      n = yes ? n.then : n.otherwise
    } else {
      const people = who(whoOf(n)).map((p) => (p.kind === 'record' ? 'Sam Patel' : p.label)).filter((p, i, a) => a.indexOf(p) === i && !told.has(p))
      people.forEach((p) => told.add(p))
      path.push({ ...base, node: n.id, step, kind: 'action', action: 'email', people })
      n = n.next
    }
  }
  return { record: found.label, told: told.size > 0, summary: `If this happened to it now, ${told.size || 'nobody'}${told.size ? told.size === 1 ? ' person' : ' people' : ''} would be told.`, path }
}
/** What "Try" offers as one types. */
export const galleryNotifications = {
  rules: {
    basePath: '/gallery/notification-rules', meta: async () => META,
    list: async () => { await pause(); return { items: rules, total: rules.length } },
    count: async () => ({ total: rules.length }),
    get: async (id: number) => rules.find((r) => r.id === id) ?? notHere(),
    create: async (v: NotificationRuleForm) => {
      await pause()
      const made = said({ id: rules.length + 1, event: v.event, event_label: EVENTS.find((e) => e.key === v.event)?.label ?? v.event, offered: true, name: v.name,
        steps: emailStep(v), active: true, version: 1, last_test_at: null, last_test_status: null, last_test_detail: null })
      rules = [...rules, made]
      return made
    },
    update: (id: number, v: NotificationRuleChange) => change(id, (r) => said({ ...r, name: v.name ?? r.name, active: v.active ?? r.active, steps: v.steps === undefined ? r.steps : v.steps })),
    deactivate: (id: number) => change(id, (r) => ({ ...r, active: false })),
    history: async () => [], suggest: async () => [], exportPath: () => '', exportCsv: notHere, importCsv: notHere, action: notHere,
    reveal: async () => ({ value: 'partner@partner.example' }),
  },
  history: { basePath: '/gallery/notifications', meta: async () => META, list: async () => { await pause(); return { items: history, total: history.length } },
    count: async () => ({ total: history.length }) },
  options: async () => ({ events: EVENTS, roles: ROLES, actions: [{ key: 'email', label: 'Send e-mail' }] }),
  people: async (q: string) => PEOPLE.filter((p) => p.name.toLowerCase().includes(q.toLowerCase())),
  tryRule: async (id: number, record: string) => { await pause(); return tried(rules.find((r) => r.id === id)!, record) },
  tryRecords: async (_: number, q: string) => ({ by_name: true, items: RECORDS
    .filter((r) => r.name.toLowerCase().includes(q.toLowerCase()) || r.value === q).map((r) => ({ id: r.value, name: r.name, hint: `#${r.value} · ${r.hint}` })) }),
  test: (id: number) => change(id, (r) => ({ ...r, last_test_at: '2026-12-21T17:00:00Z', last_test_status: 'SENT' })).then(() => undefined),
} as unknown as NotificationClient
