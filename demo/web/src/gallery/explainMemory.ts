import type { UserRead } from '@uniops/base-ui'
/** "Who can see this?" over the gallery's people: a made-up answer of the server's shape (identity/data_rules.py). */
export function explain(users: UserRead[], { user_id, action }: { user_id: number; action: string }) {
  const person = users.find((u) => u.id === user_id)?.display_name ?? 'This person'
  const verb = { read: 'see', write: 'edit', delete: 'delete', export: 'export' }[action] ?? 'see'
  const sees = user_id === 1
  const block = { cell: 'view', label: 'My unit and below', mode: 'conditions', admits: sees,
    why: sees ? null : 'Unit is under My organization units (Toronto); the invoice’s unit is East' }
  return { person, user_id, record_type: 'books.invoice', record_label: 'Invoice', record_id: 7, action, key: 'books.read', key_label: 'Read invoices',
    sees, network: ['intranet'], sources: [{ kind: 'role', name: 'Clerk', role_label: 'Clerk', org_unit_name: null, role_zone: null,
      counts_here: true, admits: sees, blocks: [block], ...(sees ? {} : { why: 'its View rows do not include it' }) }],
    summary: sees ? `${person} may ${verb} this invoice, through Clerk.` : `${person} does not ${verb} this invoice. Clerk: ${block.why}` }
}
