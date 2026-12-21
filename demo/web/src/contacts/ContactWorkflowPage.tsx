import { Hint, PageHeader, QueryState, Stack, WorkflowOverview, useListMeta, useLookup, type PermissionNode } from '@uniops/base-ui'
import { identity } from '../api'
import { contactsClient } from './contactsApi'

const flat = (nodes: PermissionNode[]): PermissionNode[] => nodes.flatMap((n) => [n, ...flat(n.children)])

/** Which live roles hold each key (themselves, or through a broader key that includes it), and each key's words. */
async function holdersOf(keys: string[]) {
  const [groups, roles] = await Promise.all([identity.permissionTree(), identity.roles.list({ page: 1, pageSize: 200 })])
  const nodes = new Map(groups.flatMap((g) => flat(g.permissions)).map((n) => [n.key, n]))
  const live = roles.items.filter((r) => r.active)
  const held = await Promise.all(live.map(async (r) => ({ label: r.label, keys: new Set((await identity.rolePermissions(r.id)).keys) })))
  return {
    who: Object.fromEntries(keys.map((k) => {
      const enough = [k, ...(nodes.get(k)?.included_in ?? []).map((b) => b.key)]
      return [k, held.filter((r) => enough.some((x) => r.keys.has(x))).map((r) => r.label)]
    })) as Record<string, string[]>,
    labels: new Map([...nodes].map(([k, n]) => [k, n.label])),
  }
}

/** The contacts' workflow for administrators: the states and steps (declared in the module, read-only here), and which
 *  roles may take each step, from the roles as they are now. */
export default function ContactWorkflowPage() {
  const meta = useListMeta(contactsClient)
  const workflow = meta.data?.capabilities?.workflow
  const keys = [...new Set((workflow?.transitions ?? []).flatMap((t) => (t.key ? [t.key] : [])))]
  const holders = useLookup(workflow ? ['key-holders', ...keys] : null, () => holdersOf(keys), { errors: 'inline' })
  return (
    <Stack gap={4}>
      <PageHeader title="Contacts workflow" />
      <Hint as="p">A contact's status and the steps between them. Who may take a step is set on Roles (a permission given to one
        person on Users is not named here); which contacts, on a role's Data access.</Hint>
      <QueryState q={meta} skeleton="h-64">{() => (workflow ? (
        <QueryState q={holders} skeleton="h-64">{(h) => (
          <WorkflowOverview workflow={workflow} label="Contacts workflow" keyLabel={(k) => h.labels.get(k) ?? k}
            who={Object.fromEntries(workflow.transitions.map((t) => [t.id, t.key ? h.who[t.key] ?? [] : []]))} />
        )}</QueryState>
      ) : null)}</QueryState>
    </Stack>
  )
}
