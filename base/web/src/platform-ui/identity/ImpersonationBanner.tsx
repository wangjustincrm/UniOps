import { useState } from 'react'
import { UserRoundCog } from 'lucide-react'
import { beforePeriod, dateAndTime } from '../primitives/format'
import { Icon } from '../primitives/Icon'
import type { IdentityMe, ImpersonationMine } from './client'

/** While a Login-as session lasts, on every screen of every tab (ux §7 H5); the app puts it in AppShell's `banner`.
 *  - In the tab that holds the session (/me's `impersonator`): who you act as, who you really are, when it ends, and
 *    "End this session".
 *  - In another tab of the same person (`elsewhere`: client.myImpersonation, a tab that acts as the person
 *    themselves): that a session runs in another tab, as whom, until when, and "End that session" — so no tab is left
 *    without a way out (a second Login-as is refused while one lives).
 *  It cannot be dismissed (no close control, Escape does nothing); its text is a status (read aloud when it appears);
 *  the button is a 40 px tap target on a phone. Nothing while no session lives. `onEnd`: ends the session
 *  (client.endImpersonation, which needs no session header) and forgets it. */
export function ImpersonationBanner({ me, elsewhere, onEnd }: {
  me: Pick<IdentityMe, 'name' | 'impersonator'> | undefined
  elsewhere?: Pick<ImpersonationMine, 'target_name' | 'expires_at'> | null
  onEnd: () => unknown | Promise<unknown>
}) {
  const [pending, setPending] = useState(false)
  if (!me) return null
  const by = me.impersonator
  const other = by ? null : elsewhere
  if (!by && !other) return null
  const ends = beforePeriod(dateAndTime((by ?? other)!.expires_at).time)  // each sentence ends in one period
  const end = async () => {
    setPending(true)
    try { await onEnd() } finally { setPending(false) }
  }
  return (
    <section aria-label="Login-as session" data-impersonation={by ? 'this-tab' : 'other-tab'}
      className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-warning-300 bg-warning-100 px-4 py-2 text-sm text-warning-900">
      <Icon icon={UserRoundCog} />
      <p role="status" className="min-w-0 flex-1">
        {by ? <>
          You are acting as <strong>{me.name}</strong>. You are really {by.name}.{ends ? <> Ends at {ends}.</> : null}
        </> : <>
          You are logged in as <strong>{other!.target_name}</strong> in another tab{ends ? <> until {ends}</> : null}.
          {' '}This tab acts as you ({me.name}).
        </>}
      </p>
      <button type="button" onClick={end} disabled={pending} aria-busy={pending || undefined}
        className="min-h-10 rounded border border-warning-400 bg-white px-3 py-1 font-medium text-warning-900 hover:bg-warning-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-warning-700 disabled:opacity-60">
        {pending ? 'Ending…' : by ? 'End this session' : 'End that session'}
      </button>
    </section>
  )
}
