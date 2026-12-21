import { Hint, PageHeader, QueryState, Stack, useListMeta, WorkflowAdmin } from '@uniops/base-ui'
import { identity } from '../api'
import { contactsClient } from './contactsApi'

/** The contacts' workflow for administrators: the states and steps (declared in the module, read-only here), which roles
 *  may take each step, and on which contacts, from the roles as they are now. */
export default function ContactWorkflowPage() {
  const meta = useListMeta(contactsClient)
  return (
    <Stack gap={4}>
      <PageHeader title="Contacts workflow" />
      <Hint as="p">A contact's status and the steps between them. Choose a step to see who may take it, and on which contacts. The permission
        itself is given on Roles (one given to one person on Users is not named here).</Hint>
      <QueryState q={meta} skeleton="h-64">{(m) => (m.capabilities?.workflow
        ? <WorkflowAdmin client={identity} workflow={m.capabilities.workflow} recordType="contacts.contact" label="Contacts workflow"
          records={{ client: contactsClient, page: '/contacts' }} /> : null)}</QueryState>
    </Stack>
  )
}
