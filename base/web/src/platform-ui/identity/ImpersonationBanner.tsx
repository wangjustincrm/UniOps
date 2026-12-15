import { useState } from 'react'
import { UserRoundCog } from 'lucide-react'
import { dateAndTime } from '../primitives/format'
import { Icon } from '../primitives/Icon'
import type { IdentityMe } from './client'

/** While a Login-as session lasts (/me's `impersonator`): who you are signed in as, by whom, until when, and the way
 *  back. It cannot be dismissed; it is read aloud once (a status), and the app puts it in AppShell's `banner`, above
 *  every screen. Nothing while not impersonating. `onEnd`: "Back to my account" (the app ends the session —
 *  client.endImpersonation — and forgets it). */
export function ImpersonationBanner({ me, onEnd }: {
  me: Pick<IdentityMe, 'name' | 'impersonator'> | undefined
  onEnd: () => unknown | Promise<unknown>
}) {
  const [pending, setPending] = useState(false)
  const by = me?.impersonator
  if (!me || !by) return null
  const ends = dateAndTime(by.expires_at).time
  const back = async () => {
    setPending(true)
    try { await onEnd() } finally { setPending(false) }
  }
  return (
    <div role="status" data-impersonation
      className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-warning-300 bg-warning-100 px-4 py-2 text-sm text-warning-900">
      <Icon icon={UserRoundCog} />
      <span>You are signed in as <strong>{me.name}</strong> (by {by.name}){ends ? ` · ends ${ends}` : ''}</span>
      <button type="button" onClick={back} disabled={pending} aria-busy={pending || undefined}
        className="ml-auto rounded border border-warning-400 bg-white px-3 py-1 font-medium text-warning-900 hover:bg-warning-50 disabled:opacity-60">
        {pending ? 'Going back…' : 'Back to my account'}
      </button>
    </div>
  )
}
