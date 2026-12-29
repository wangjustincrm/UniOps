import { useState } from 'react'
import { ActionButton } from '../patterns/ActionButton'
import { useCan } from '../patterns/permissions'
import { QueryState } from '../patterns/QueryState'
import { Section } from '../patterns/Section'
import { NoticeScope } from '../patterns/TableStatusBar'
import { useLookup } from '../patterns/useRecord'
import type { ColumnDef } from '../primitives/DataTable'
import { formatDateTime } from '../primitives/format'
import { Cluster, Stack } from '../primitives/Layout'
import { LocalTable } from '../primitives/LocalTable'
import { PageHeader } from '../primitives/PageHeader'
import { Badge } from '../primitives/shell'
import { Text } from '../primitives/Text'
import type { IdentityClient, ProviderClientRead, ProviderKey, ProviderRead } from './client'
import { ReasonDialog } from './UserSignInTab'
import { SignInCodeModeSection } from './SignInCodeModeSection'

const STATE: Record<ProviderKey['state'], { label: string; variant: 'success' | 'info' | 'neutral' | 'warning' }> = {
  next: { label: 'Next', variant: 'info' }, current: { label: 'Signing now', variant: 'success' },
  previous: { label: 'Previous', variant: 'neutral' }, dropped: { label: 'Dropped', variant: 'neutral' },
}
const KIND: Record<ProviderKey['kind'], string> = { first: 'The first key', schedule: 'On schedule', administrator: 'Rotate now' }
const when = (v: string | null) => (v ? formatDateTime(v) : '—')
const days = (seconds: number) => (seconds % 86400 === 0 ? `${seconds / 86400} day${seconds === 86400 ? '' : 's'}` : `${Math.round(seconds / 3600)} hours`)

/** The sign-in provider (provider slice 5): who is asked for a sign-in code (SignInCodeModeSection), its signing
 *  keys and their rotation, and its clients. Read-only with
 *  identity.provider.read; "Rotate now" with identity.provider.rotate (a reason; the new key is published at once and
 *  signs only after the publish-ahead time, as every key does). Never a private key or a client secret. */
export function SignInProviderPage({ client }: { client: IdentityClient }) {
  const q = useLookup(['identity', 'provider'], client.provider)
  const [asking, setAsking] = useState(false)
  const rotate = useCan('identity.provider.rotate')
  const keys: ColumnDef<ProviderKey, unknown>[] = [
    { id: 'state', header: 'State', cell: ({ row }) => <Badge variant={STATE[row.original.state].variant}>{STATE[row.original.state].label}</Badge> },
    { id: 'kid', header: 'Key id', cell: ({ row }) => <Text size="sm" className="font-mono">{row.original.kid.slice(0, 12)}…</Text> },
    { id: 'from', header: 'Signs from', cell: ({ row }) => when(row.original.signs_from) },
    { id: 'until', header: 'Signs until', cell: ({ row }) => when(row.original.signs_until) },
    { id: 'published', header: 'Published until', cell: ({ row }) => when(row.original.published_until) },
    { id: 'kind', header: 'Made', cell: ({ row }) => `${KIND[row.original.kind]}${row.original.created_at ? ` · ${formatDateTime(row.original.created_at)}` : ''}` },
  ]
  const clients: ColumnDef<ProviderClientRead, unknown>[] = [
    { id: 'name', header: 'Module', cell: ({ row }) => `${row.original.name} (${row.original.client_id})` },
    { id: 'redirect', header: 'Sign-in returns to', cell: ({ row }) => row.original.redirect_uris.join(', ') },
    { id: 'after', header: 'After sign-out', cell: ({ row }) => row.original.post_logout_redirect_uris.join(', ') || '—' },
    { id: 'told', header: 'Told of sign-outs at', cell: ({ row }) => row.original.backchannel_logout_uri ?? '—' },
  ]
  const why = (p: ProviderRead) => !p.rotating ? 'The keys do not rotate here: no key-encryption key is set.'
    : p.keys.some((k) => k.state === 'next') ? 'A next key is already waiting to sign.' : undefined
  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Sign-in provider" />
      <QueryState q={q}>
        {(p) => (
          <Stack gap={6}>
            <NoticeScope><SignInCodeModeSection client={client} /></NoticeScope>
            <Section title="Signing keys">
              {/* Its own notice scope: a page that is neither a list nor a sheet has none, and the dialog's "published"
                  words would be dropped (seen in the browser, 2026-12-17). */}
              <NoticeScope>
              <Cluster gap={2}>
                {rotate && (
                  <ActionButton size="sm" permission="identity.provider.rotate" disabled={why(p) !== undefined}
                    disabledReason={why(p)} onAction={() => setAsking(true)}>Rotate now</ActionButton>
                )}
              </Cluster>
              <Text size="sm" tone="muted">
                {p.rotating
                  ? `Each key signs for ${p.rotate_days} days. The next one is published ${days(p.publish_ahead_seconds)} before it signs, and an old one stays published ${days(p.keep_seconds)} after it stops, until every token it signed has expired.`
                  : 'One key, from the configuration: it does not rotate.'}
              </Text>
              <LocalTable<ProviderKey> ariaLabel="Signing keys" columns={keys} rows={p.keys} rowKey={(k) => k.kid} emptyTitle="No key yet" />
              {asking && (
                <ReasonDialog title="Rotate the signing key now" permission="identity.provider.rotate" action="Rotate"
                  description={`A new key is published at once and signs ${days(p.publish_ahead_seconds)} from now; the current one keeps signing until then. Nobody is signed out.`}
                  done={(r) => { const next = (r as ProviderRead).keys.find((k) => k.state === 'next'); return next ? `A new key is published and signs from ${when(next.signs_from)} (the current one signs until then).` : 'Done' }}
                  onDone={async (reason) => { const out = await client.rotateKey(reason); await q.refetch(); return out }}
                  onClose={() => setAsking(false)} />
              )}
              </NoticeScope>
            </Section>
            <Section title="Modules that sign in here">
              <Text size="sm" tone="muted">Issuer: {p.issuer}</Text>
              <LocalTable<ProviderClientRead> ariaLabel="Modules that sign in here" columns={clients} rows={p.clients} rowKey={(c) => c.client_id} emptyTitle="None" />
            </Section>
          </Stack>
        )}
      </QueryState>
    </div>
  )
}
