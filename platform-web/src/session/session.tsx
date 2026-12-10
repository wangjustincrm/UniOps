// Session and bootstrap (FE §4.2.1, contract §10): `/app-config` first, then the app.
//
// Every bootstrap gets a ticket; only the latest ticket's answer is used, and it sets the fence's actor tag and the
// session config together, in one synchronous step (a late `/app-config` answer of the previous account can never
// bring that account back). When the fence trips (an answer for another actor), every query is cancelled and the
// whole cache cleared before `/app-config` is read again, so nothing of the previous account is shown or reused. Focus revalidation reads `/app-config` as a background request: it never extends the session,
// but it is how a tab learns that another tab signed in as someone else.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createContext, Fragment, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from 'react'

import { ApiProblem, ClientRefusal } from '../transport/send'
import { isBootstrapReader, type BootstrapReader } from './bootstrap'
import { compatState } from '../transport/compat'
import { actorFence } from './fence'

export interface AppConfigLike {
  readonly actor: { readonly kind: string; readonly id: string; readonly displayName: string }
  readonly permissions: readonly string[]
  readonly businessZone: string
  readonly displayZone: string
  readonly locale: string
}

export type SessionState<C extends AppConfigLike = AppConfigLike> =
  | { readonly status: 'loading' }
  | { readonly status: 'signed_out' }
  | { readonly status: 'error'; readonly code: string }
  | { readonly status: 'ready'; readonly config: C; readonly actorTag: string; readonly generation: number }


export class SessionStore<C extends AppConfigLike = AppConfigLike> {
  private state: SessionState<C> = { status: 'loading' }
  private listeners = new Set<() => void>()
  private generation = 0
  /** The latest bootstrap's ticket; sign-out also moves it, so no earlier bootstrap can sign the tab back in. */
  private ticket = 0
  /** The code of the last failed background revalidation, for diagnostics; the state stays 'ready'. */
  lastBackgroundError: string | null = null

  constructor(readonly queryClient: QueryClient, private readonly load: BootstrapReader<C>) {
    // Only the generated bootstrap reader may hand an actor tag to the session (review of f92591c4).
    if (!isBootstrapReader(load)) throw new ClientRefusal('client.bootstrap_reader_required')
  }

  /** Listen to the fence while mounted (PlatformProvider's effect). The returned detach also supersedes any
   *  bootstrap still in flight, so a store that was replaced or unmounted never restarts or commits again. */
  attach(): () => void {
    const off = actorFence.subscribe((event) => {
      if (event === 'tripped') void this.restart()
    })
    return () => {
      off()
      this.ticket += 1
    }
  }

  get = (): SessionState<C> => this.state
  subscribe = (l: () => void): (() => void) => {
    this.listeners.add(l)
    return () => this.listeners.delete(l)
  }

  private set(s: SessionState<C>): void {
    this.state = s
    for (const l of [...this.listeners]) l()
  }

  async bootstrap(background = false): Promise<void> {
    const ticket = ++this.ticket
    try {
      const { config, actorTag: tag } = await this.load({ background })
      if (ticket !== this.ticket) return                      // superseded: the newer bootstrap decides
      // From here to set(): synchronous, so the tag and the config are committed together.
      const prev = this.state.status === 'ready' ? this.state.actorTag : null
      if (prev !== tag) {
        this.dropEverything()
        this.generation += 1
      }
      actorFence.adopt(tag)
      this.set({ status: 'ready', config, actorTag: tag, generation: this.generation })
    } catch (e) {
      if (ticket !== this.ticket) return
      if (e instanceof ApiProblem && e.status === 401) {
        this.signedOut()
      } else if (background && this.state.status === 'ready' && !isTagMissing(e) &&
          (actorTagOf(e) === null || actorTagOf(e) === this.state.actorTag)) {
        // A failed focus revalidation that still belongs to this actor, or to no actor (network not back yet, a 5xx
        // from a proxy), changes nothing: the app stays mounted. A problem tagged with ANOTHER actor (e.g. 403 for an
        // account that signed in elsewhere) and a contract violation (2xx without the tag) fall through below.
        this.lastBackgroundError = e instanceof ApiProblem || e instanceof ClientRefusal ? e.code : 'client.network'
      } else {
        // Leaving 'ready' for 'error': nothing of the previous actor stays in the cache or the fence.
        if (this.state.status === 'ready') {
          this.dropEverything()
          actorFence.clear()
        }
        this.set({ status: 'error', code: e instanceof ApiProblem || e instanceof ClientRefusal ? e.code : 'client.network' })
      }
    }
  }

  /** The fence tripped: nothing of the previous actor survives, then the new actor is bootstrapped. */
  async restart(): Promise<void> {
    this.dropEverything()
    this.set({ status: 'loading' })
    await this.bootstrap()
  }

  /** A 401 on an interactive request: the session ended (expiry or sign-out elsewhere). */
  signedOut(): void {
    this.ticket += 1
    actorFence.clear()
    this.dropEverything()
    this.set({ status: 'signed_out' })
  }

  /** Synchronous on purpose: callers commit the next state in the same step. */
  private dropEverything(): void {
    void this.queryClient.cancelQueries()
    this.queryClient.clear()
  }
}

/** Whose answer a failed bootstrap was: the tag a problem or a refusal carries; null for network errors. */
function actorTagOf(e: unknown): string | null {
  return e instanceof ApiProblem || e instanceof ClientRefusal ? e.actorTag : null
}

/** A 2xx without the tag breaks the contract: it never keeps the previous actor. */
function isTagMissing(e: unknown): boolean {
  return e instanceof ClientRefusal && e.code === 'client.actor_tag_missing'
}

const SessionContext = createContext<SessionStore | null>(null)

export function createPlatformQueryClient(onUnauthorized: () => void): QueryClient {
  const isUnauthorized = (e: unknown) => e instanceof ApiProblem && e.status === 401
  const qc: QueryClient = new QueryClient({
    defaultOptions: {
      // FD-5: the transport decides; no retry, no refetch on focus (the session revalidates instead)
      queries: { retry: false, networkMode: 'always', refetchOnWindowFocus: false, staleTime: 0 },
      mutations: { retry: false, networkMode: 'always' },
    },
  })
  qc.getQueryCache().config.onError = (e) => { if (isUnauthorized(e)) onUnauthorized() }
  qc.getMutationCache().config.onError = (e) => { if (isUnauthorized(e)) onUnauthorized() }
  return qc
}

export interface PlatformProviderProps<C extends AppConfigLike> {
  /** The generated bootstrap reader (`platformAppConfigGet` from platform.gen.ts). */
  readonly loadConfig: BootstrapReader<C>
  readonly compat: number
  readonly children: ReactNode
}

export function PlatformProvider<C extends AppConfigLike>({ loadConfig, compat, children }: PlatformProviderProps<C>) {
  const store = useMemo(() => {
    compatState.configure(compat)
    let s: SessionStore<C> | null = null
    const qc = createPlatformQueryClient(() => s?.signedOut())
    s = new SessionStore<C>(qc, loadConfig)
    return s
  }, [loadConfig, compat])
  useEffect(() => {
    const detach = store.attach()
    void store.bootstrap()
    const revalidate = () => { if (store.get().status === 'ready') void store.bootstrap(true) }
    window.addEventListener('focus', revalidate)
    return () => {
      window.removeEventListener('focus', revalidate)
      detach()
    }
  }, [store])
  return (
    <SessionContext.Provider value={store as unknown as SessionStore}>
      <QueryClientProvider client={store.queryClient}><ActorBoundary store={store}>{children}</ActorBoundary></QueryClientProvider>
    </SessionContext.Provider>
  )
}

/** A new actor remounts everything below: no component state of the previous account survives (the query cache
 *  is already cleared). Keyed by the session generation, which changes only when the actor tag changes. */
function ActorBoundary({ store, children }: { store: SessionStore<AppConfigLike>; children: ReactNode }) {
  const state = useSyncExternalStore(store.subscribe, store.get)
  return <Fragment key={state.status === 'ready' ? state.generation : 0}>{children}</Fragment>
}

export function useSessionStore(): SessionStore {
  const s = useContext(SessionContext)
  if (!s) throw new Error('PlatformProvider is missing')
  return s
}

export function useSession<C extends AppConfigLike = AppConfigLike>(): SessionState<C> {
  const s = useSessionStore()
  return useSyncExternalStore(s.subscribe, s.get) as SessionState<C>
}

/** `<Can>`/`useCan` (FE §4.7): hides only; the server decides. */
export function useCan(permission: string | null | undefined): boolean {
  const s = useSession()
  return !permission || (s.status === 'ready' && s.config.permissions.includes(permission))
}

/** The same question for a list of keys known only at run time. Outside a PlatformProvider every key is refused. */
export function useHolds(): (permission: string | null) => boolean {
  const store = useContext(SessionContext)
  const state = useSyncExternalStore(store?.subscribe ?? noSubscription, store?.get ?? noSession)
  return (permission) => permission === null || (state.status === 'ready' && state.config.permissions.includes(permission))
}
const noSubscription = () => () => {}
const LOADING: SessionState = { status: 'loading' }
const noSession = () => LOADING

export function useCompatSkewed(): boolean {
  return useSyncExternalStore(compatState.subscribe, compatState.isSkewed)
}
