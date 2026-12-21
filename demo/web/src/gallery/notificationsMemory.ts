import type { NotificationClient, NotificationRecipient, NotificationRow, NotificationRule, NotificationRuleForm } from '@uniops/base-ui'

// Notification rules and their history in memory (NotificationsPage), as uniops_base/notifications gives them.

const pause = () => new Promise<void>((res) => setTimeout(res, 120))
const PEOPLE = [{ user_id: 'u-dana', name: 'Dana Clarke' }, { user_id: 'u-lee', name: 'Lee Martin' }, { user_id: 'u-sam', name: 'Sam Patel' }]
const ROLES = [{ id: 1, label: 'Contacts manager' }, { id: 2, label: 'Security' }]
const RECORD: NotificationRecipient[] = [
  { kind: 'record', id: 'owner_id', label: 'Owner', active: true },
  { kind: 'record', id: 'owner_id:managers', label: "Owner's managers", active: true },
]
const EVENTS = [
  { key: 'contact.deactivated', label: 'Contact deactivated', kind: 'Contacts', happens: 'a contact is deactivated', record: RECORD },
  { key: 'import.failed', label: 'Import failed', kind: 'Imports', happens: 'an import fails', record: [] },
]

const who = (v: Partial<NotificationRuleForm>): NotificationRecipient[] => [
  ...(v.users ?? []).map((id) => ({ kind: 'user' as const, id, label: PEOPLE.find((p) => p.user_id === id)?.name ?? id, active: true })),
  ...(v.roles ?? []).map((id) => ({ kind: 'role' as const, id: String(id), label: ROLES.find((r) => String(r.id) === String(id))?.label ?? String(id), active: true })),
  ...(v.record ?? []).flatMap((id) => RECORD.filter((r) => r.id === id)),
]
const of = (r: NotificationRule, kind: string) => r.recipients.filter((x) => x.kind === kind).map((x) => x.id)

function said(r: Omit<NotificationRule, 'sentence'>): NotificationRule {
  const n = r.external ? r.external.split(',').length : 0
  const told = [...r.recipients.map((x) => (x.kind === 'role' ? `everyone with the role ${x.label}`
    : x.kind === 'record' ? `the record's ${x.label.toLowerCase()}` : x.label)), ...(n ? [`${n} external address${n === 1 ? '' : 'es'}`] : [])]
  const list = told.length > 1 ? `${told.slice(0, -1).join(', ')} and ${told.at(-1)}` : told[0] ?? 'nobody'
  return { ...r, sentence: `When ${EVENTS.find((e) => e.key === r.event)?.happens}, e-mail ${list}.` }
}

let rules: NotificationRule[] = [
  said({ id: 1, event: 'contact.deactivated', event_label: 'Contact deactivated', offered: true, name: 'Tell the owner', channel: 'EMAIL', external: null,
    recipients: who({ record: ['owner_id', 'owner_id:managers'] }), active: true, version: 1, last_test_at: '2026-12-18T15:02:00Z', last_test_status: 'SENT', last_test_detail: null }),
  said({ id: 2, event: 'import.failed', event_label: 'Import failed', offered: true, name: 'Failed imports', channel: 'EMAIL', external: 'p•••@partner.example',
    recipients: who({ users: ['u-dana'], roles: ['1'] }), active: true, version: 3, last_test_at: null, last_test_status: null, last_test_detail: null }),
]
const history: NotificationRow[] = [
  { id: 4, at: '2026-12-18T16:05:00Z', event: 'contact.deactivated', event_label: 'Contact deactivated', rule_name: 'Tell the owner', record_type: 'contacts.contact', record_id: null,
    subject: 'Contact deactivated: 480 more', people: 'Dana Clarke', external: null, test: false, outcome: 'SENT',
    detail: 'Stands for 480 more records: a rule sends at most 20 mails of their own for one change', attempts: 1, sent_at: '2026-12-18T16:05:02Z' },
  { id: 3, at: '2026-12-18T15:20:00Z', event: 'import.failed', event_label: 'Import failed', rule_name: 'Failed imports', record_type: 'imports.run', record_id: '12',
    subject: 'Import failed: contacts.csv', people: 'Dana Clarke, Lee Martin', external: 'p•••@partner.example', test: false, outcome: 'FAILED', detail: 'The mail server did not answer (3 tries)', attempts: 3, sent_at: null },
  { id: 2, at: '2026-12-18T15:02:00Z', event: 'contact.deactivated', event_label: 'Contact deactivated', rule_name: 'Tell the owner', record_type: 'contacts.contact', record_id: null,
    subject: '[Test] Contact deactivated: Maple Foods', people: 'Gallery User', external: null, test: true, outcome: 'SENT', detail: null, attempts: 1, sent_at: '2026-12-18T15:02:01Z' },
  { id: 1, at: '2026-12-17T19:41:00Z', event: 'contact.deactivated', event_label: 'Contact deactivated', rule_name: 'Tell the owner', record_type: 'contacts.contact', record_id: '40',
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

export const galleryNotifications = {
  rules: {
    basePath: '/gallery/notification-rules', meta: async () => META,
    list: async () => { await pause(); return { items: rules, total: rules.length } },
    count: async () => ({ total: rules.length }),
    get: async (id: number) => rules.find((r) => r.id === id) ?? notHere(),
    create: async (v: NotificationRuleForm) => {
      await pause()
      const made = said({ id: rules.length + 1, event: v.event, event_label: EVENTS.find((e) => e.key === v.event)?.label ?? v.event, offered: true, name: v.name,
        channel: 'EMAIL', external: v.external || null, recipients: who(v), active: true, version: 1, last_test_at: null, last_test_status: null, last_test_detail: null })
      rules = [...rules, made]
      return made
    },
    update: (id: number, v: Partial<NotificationRuleForm>) => change(id, (r) => said({ ...r, name: v.name ?? r.name, active: v.active ?? r.active,
      external: v.external === undefined ? r.external : v.external || null,
      recipients: who({ users: v.users ?? of(r, 'user'), roles: v.roles ?? of(r, 'role'), record: v.record ?? of(r, 'record') }) })),
    deactivate: (id: number) => change(id, (r) => ({ ...r, active: false })),
    history: async () => [], suggest: async () => [], exportPath: () => '', exportCsv: notHere, importCsv: notHere, action: notHere,
    reveal: async () => ({ value: 'partner@partner.example' }),
  },
  history: { basePath: '/gallery/notifications', meta: async () => META, list: async () => { await pause(); return { items: history, total: history.length } },
    count: async () => ({ total: history.length }) },
  options: async () => ({ events: EVENTS, roles: ROLES, channels: ['EMAIL'] }),
  people: async (q: string) => PEOPLE.filter((p) => p.name.toLowerCase().includes(q.toLowerCase())),
  test: (id: number) => change(id, (r) => ({ ...r, last_test_at: '2026-12-21T17:00:00Z', last_test_status: 'SENT' })).then(() => undefined),
} as unknown as NotificationClient
