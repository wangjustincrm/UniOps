import { PageHeader, Stack, Text, useCan, useLookup } from '@uniops/base-ui'
import { api, type Me } from './api'

/** The demo's landing page: who is signed in (demo) and what they may do here. */
export default function HomePage() {
  const me = useLookup(['me'], () => api.get<Me>('/me')).data
  const manage = useCan('contacts.manage')
  return (
    <Stack gap={4}>
      <PageHeader title="Home" />
      <Text as="p" size="sm">
        {me ? `Signed in as ${me.name}.` : 'Loading…'} {manage ? 'You can view and change contacts.' : 'You can view contacts.'}
      </Text>
      {me && (
        <Stack as="ul" gap={1} size="sm" tone="muted" aria-label="Your permissions" className="list-disc pl-6">
          {me.permissions.map((p) => <li key={p}><code>{p}</code></li>)}
        </Stack>
      )}
    </Stack>
  )
}
