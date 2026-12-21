import { QueryState, RecordStatus, Stack, StateBadge, StatusHistory, useActionHost, useListMeta, useLookup } from '@uniops/base-ui'
import { contactsClient, type ContactRead } from './contactsApi'

// The contact's workflow on its record and in the list (docs/design/components.md §5): the states, the steps and their
// words come from the server's /meta, never written here.
const useFlow = () => useListMeta(contactsClient).data?.capabilities?.workflow

/** The list's Status column. */
export function StatusCell({ row }: { row: ContactRead }) {
  return <StateBadge workflow={useFlow()} state={row.status} />
}

/** The contact's audit history: its state's age and its status history read it once. */
const useHistory = (row: ContactRead) => useLookup(['status-history', contactsClient.basePath, row.id, row.version],
  () => contactsClient.history(row.id), { errors: 'inline' })

/** The record's state and its next steps, as this person may take them (the server's /allowed). */
export function ContactStatus({ row }: { row: ContactRead }) {
  const workflow = useFlow()
  const host = useActionHost<ContactRead>()
  const allowed = useLookup(['record-allowed', contactsClient.basePath, row.id, row.version], () => contactsClient.allowed!(row.id),
    { retry: false, errors: 'inline' })
  const past = useHistory(row)
  if (!workflow || !host) return null
  return <RecordStatus workflow={workflow} state={row.status} transitions={allowed.data?.transitions ?? []} record={row} host={host} entries={past.data} />
}

/** The steps the contact has taken: who, when, from where to where, why. */
export function ContactStatusHistory({ row }: { row: ContactRead }) {
  const workflow = useFlow()
  const q = useHistory(row)
  return (
    <Stack gap={2}>
      <QueryState q={q} skeleton="h-16">{(entries) => (workflow ? <StatusHistory workflow={workflow} entries={entries} /> : null)}</QueryState>
    </Stack>
  )
}
