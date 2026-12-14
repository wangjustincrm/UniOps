import { useQuery } from '@tanstack/react-query'
import { PageHeader, useCan } from '@uniops/base-ui'
import { api, type Me } from './api'

/** The demo's landing page: who is signed in (demo) and what they may do here. */
export default function HomePage() {
  const me = useQuery({ queryKey: ['me'], queryFn: () => api.get<Me>('/me') })
  const manage = useCan('contacts.manage')
  return (
    <div className="space-y-4">
      <PageHeader title="Home" />
      <p className="text-sm text-neutral-700">
        {me.data ? `Signed in as ${me.data.name}.` : 'Loading…'} {manage ? 'You can view and change contacts.' : 'You can view contacts.'}
      </p>
      {me.data && (
        <ul aria-label="Your permissions" className="list-disc pl-6 text-sm text-neutral-600">
          {me.data.permissions.map((p) => <li key={p}><code>{p}</code></li>)}
        </ul>
      )}
    </div>
  )
}
