import { Collapsible, NavCards, PageHeader, RollupChart, Section, Stack, Text, createRollupClient, useCan, useLookup } from '@uniops/base-ui'
import { api, type Me } from './api'

// Contacts per organization unit (the server's ContactsByUnit): only the contacts this person could open.
const byUnit = createRollupClient(api, '/rollups/contacts-by-unit')
const ACTIVE = [{ value: true, label: 'Active' }, { value: false, label: 'Not active' }]

/** The demo's landing page: who is signed in (demo), what they may do, and the pages they may open (the menu's, as
 *  cards); the raw permission keys only behind "Details (for admins)" (UX round 4 M1). */
export default function HomePage() {
  const me = useLookup(['me'], () => api.get<Me>('/me')).data
  const manage = useCan('contacts.manage')
  const read = useCan('contacts.read')
  return (
    <Stack gap={4}>
      <PageHeader title="Home" />
      <Text as="p" size="sm">
        {me ? `Signed in as ${me.name}.` : 'Loading…'} {manage ? 'You can view and change contacts.' : 'You can view contacts.'}
      </Text>
      <NavCards exclude={['/home']} />
      {read && (
        <Section title="Your contacts by unit">
          <Text size="sm" tone="muted">Only the contacts you can open are counted.</Text>
          <RollupChart client={byUnit} label="Contacts per unit" records="contacts" record="contact" node="unit" split={ACTIVE} height={220} />
        </Section>
      )}
      {me && (
        <Collapsible title="Details (for admins)">
          <Stack as="ul" gap={1} size="sm" tone="muted" aria-label="Your permissions" className="list-disc px-3 pb-3 pl-9">
            {me.permissions.map((p) => <li key={p}><code>{p}</code></li>)}
          </Stack>
        </Collapsible>
      )}
    </Stack>
  )
}
