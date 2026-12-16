import { Collapsible, NavCards, PageHeader, Stack, Text, useCan, useLookup } from '@uniops/base-ui'
import { api, type Me } from './api'

/** The demo's landing page: who is signed in (demo), what they may do, and the pages they may open (the menu's, as
 *  cards); the raw permission keys only behind "Details (for admins)" (UX round 4 M1). */
export default function HomePage() {
  const me = useLookup(['me'], () => api.get<Me>('/me')).data
  const manage = useCan('contacts.manage')
  return (
    <Stack gap={4}>
      <PageHeader title="Home" />
      <Text as="p" size="sm">
        {me ? `Signed in as ${me.name}.` : 'Loading…'} {manage ? 'You can view and change contacts.' : 'You can view contacts.'}
      </Text>
      <NavCards exclude={['/home']} />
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
