// The one way a generated proxy reaches the server (FE §4.2, contract §8): the cookieCsrf strategy.
//
// - same-origin `fetch`, the browser attaches the HttpOnly session cookie; unsafe methods send `X-CSRF-Token`
//   equal to the readable `__Host-csrf` cookie; `X-Request-Kind: background` when the caller says so;
// - every answer of an `authenticated` operation must carry `X-Actor`. A 2xx/304 without it is
//   `client.actor_tag_missing`; a tag that differs from the current actor's trips the actor fence: the answer is
//   dropped (never returned, never cached) and the session store learns the new actor (`ActorFence`);
// - the fence epoch is noted when the request is sent and checked when the header arrives and again after the body:
//   any account change in between (A → B → A included) drops the answer, tagged or not, so a late 401 or a late
//   error of the previous account can never sign the new one out;
// - `X-Api-Compat` other than the generated client's epoch marks the service skewed (`compatState`);
// - a Problem body becomes an `ApiProblem` with its code, field errors and correlation id.
import { actorFence } from '../session/fence'
import { compatState } from './compat'

export type QueryValue = string | number | boolean
export interface ListQuery {
  readonly q?: string
  readonly filter?: readonly string[]
  readonly sort?: string
  readonly page?: number
  readonly size?: number
  /** A keyset read (``history``): the ``nextAfter`` of the page before. */
  readonly after?: string
}

export interface SendOptions {
  /** Polling, prefetch and focus revalidation: authenticated as usual, never extends the session (§8.5). */
  readonly background?: boolean
  readonly signal?: AbortSignal
  readonly correlationId?: string
  /** One user intent (contract §8.1): a repeat with this key is done once and answered with the first result. */
  readonly idempotencyKey?: string
}

export interface OperationLike {
  readonly operationId: string
  /** `x-platform-op.op` (list, get, …, app_config). */
  readonly kind?: string
  readonly method: string
  readonly path: string
  readonly routeClass: string
}

export interface SendArgs extends SendOptions {
  readonly path?: Readonly<Record<string, string | number>>
  readonly query?: ListQuery
  readonly body?: unknown
}

export interface FieldErrorOut { readonly loc: readonly (string | number)[]; readonly code: string; readonly params: Readonly<Record<string, unknown>> }

export class ApiProblem extends Error {
  /** The answer's `X-Actor`, when it had one: whose answer this problem is (the session reads it on a bootstrap). */
  actorTag: string | null = null
  /** `Retry-After` of the answer, 1–10 s (read for 409 `idempotency.in_progress`). */
  retryAfterSeconds = 1
  constructor(
    readonly status: number,
    readonly code: string,
    readonly title: string,
    readonly errors: readonly FieldErrorOut[],
    readonly correlationId: string | null,
  ) {
    super(`${status} ${code}`)
    this.name = 'ApiProblem'
  }
}

/** A client-side refusal (never reached the caller's data): `client.actor_tag_missing`, `client.actor_changed`. */
export class ClientRefusal extends Error {
  /** The answer's `X-Actor` when the refusal is about a tagged answer (a bootstrap body that could not be read). */
  constructor(readonly code: string, readonly actorTag: string | null = null) {
    super(code)
    this.name = 'ClientRefusal'
  }
}

const UNSAFE = new Set(['POST', 'PATCH', 'PUT', 'DELETE'])

export function readCookie(name: string): string {
  const m = document.cookie.match(new RegExp('(?:^|; )' + name.replace(/[-_]/g, '\\$&') + '=([^;]*)'))
  return m ? decodeURIComponent(m[1]) : ''
}

/** A key segment (contract §2.1): encodeURIComponent; a segment that is exactly "-" travels as "%2D". */
export function keySegment(value: string | number): string {
  const text = String(value)
  return text === '-' ? '%2D' : encodeURIComponent(text)
}

export function buildUrl(op: OperationLike, args: SendArgs): string {
  const path = op.path.replace(/\{([^}]+)\}/g, (_, name: string) => {
    const v = args.path?.[name]
    if (v === undefined) throw new Error(`missing path parameter ${name}`)
    return keySegment(v)
  })
  const q = new URLSearchParams()
  const query = args.query ?? {}
  if (query.q) q.append('q', query.q)
  for (const f of query.filter ?? []) q.append('filter', f)
  if (query.sort) q.append('sort', query.sort)
  if (query.page) q.append('page', String(query.page))
  if (query.size) q.append('size', String(query.size))
  if (query.after) q.append('after', query.after)
  const s = q.toString()
  return s ? `${path}?${s}` : path
}

/** Every generated proxy function: the fenced exchange. There is no option that turns the fence off. */
/** How often a keyed write still being processed elsewhere is asked again, `Retry-After` apart (contract §5). */
export const IN_PROGRESS_TRIES = 5

export async function send<T>(op: OperationLike, args: SendArgs = {}): Promise<T> {
  for (let attempt = 1; ; attempt++) {
    try {
      return (await exchange<T>(op, args, false)).body
    } catch (e) {
      // the same key is still running (a double click, a retried request): wait, then ask again with the same key
      if (!(e instanceof ApiProblem && e.code === 'idempotency.in_progress' && args.idempotencyKey) || attempt >= IN_PROGRESS_TRIES) throw e
      await new Promise((resolve) => setTimeout(resolve, e.retryAfterSeconds * 1000))
    }
  }
}

/** A fresh `Idempotency-Key` for one user intent. */
export function newIntentKey(): string {
  return crypto.randomUUID()
}

/** Internal (not exported from the package entry): only `defineBootstrap`'s reader calls it. The answer is not
 *  checked against the fence; its tag is returned with the body for the session store to commit together. */
export async function sendBootstrap<T>(op: OperationLike, args: SendArgs = {}): Promise<{ body: T; tag: string }> {
  const { body, tag } = await exchange<T>(op, args, true)
  if (!tag) throw new ClientRefusal('client.actor_tag_missing')
  return { body, tag }
}

async function exchange<T>(op: OperationLike, args: SendArgs, bootstrap: boolean): Promise<{ body: T; tag: string | null }> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (args.body !== undefined) headers['Content-Type'] = 'application/json'
  if (UNSAFE.has(op.method)) headers['X-CSRF-Token'] = readCookie('__Host-csrf')
  if (args.background) headers['X-Request-Kind'] = 'background'
  if (args.correlationId) headers['X-Correlation-ID'] = args.correlationId
  if (args.idempotencyKey) headers['Idempotency-Key'] = args.idempotencyKey
  // Fenced: every authenticated answer except the bootstrap's (which the session store fences with its tickets).
  const fenced = op.routeClass === 'authenticated' && !bootstrap
  const epochAtSend = actorFence.epoch
  const stillSameActor = () => {
    if (fenced && actorFence.epoch !== epochAtSend) {
      actorFence.late()
      throw new ClientRefusal('client.actor_changed')
    }
  }
  let res: Response
  try {
    res = await fetch(buildUrl(op, args), {
      method: op.method, headers, credentials: 'same-origin', cache: 'no-store', signal: args.signal,
      body: args.body === undefined ? undefined : JSON.stringify(args.body),
    })
  } catch (e) {
    stillSameActor()
    throw e
  }
  compatState.observe(res.headers.get('X-Api-Compat'))
  const tag = res.headers.get('X-Actor')
  if (op.routeClass === 'authenticated') {
    stillSameActor()                                  // before anything else, a 401 without a tag included
    // contract §8.2: a 2xx *or 304* without the tag is client.actor_tag_missing (dropped, nothing cached).
    // A 304 is not expected at all (cache: 'no-store', no conditional headers): a tagged one passes the fence check
    // below and then ends as the problem `http.304`, never as data.
    if ((res.ok || res.status === 304) && !tag) throw new ClientRefusal('client.actor_tag_missing')
    if (fenced && tag && !actorFence.accept(tag)) throw new ClientRefusal('client.actor_changed')
  }
  if (!res.ok) {
    const problem = await problemOf(res)
    problem.retryAfterSeconds = Math.min(10, Math.max(1, Number(res.headers.get('Retry-After')) || 1))
    stillSameActor()
    problem.actorTag = tag
    throw problem
  }
  let body: unknown
  try {
    body = res.status === 204 ? undefined : await res.json()
  } catch (e) {
    stillSameActor()                                  // a body that fails after a switch is the previous account's
    // A bootstrap answer's tag was never checked: keep it on the error, so the session can tell whose answer it was.
    // A fenced answer's tag already matched the current actor, and a public answer has none: their error reaches the
    // caller as it is.
    if (bootstrap && tag) throw new ClientRefusal('client.body_unreadable', tag)
    throw e
  }
  stillSameActor()
  return { body: body as T, tag }
}

async function problemOf(res: Response): Promise<ApiProblem> {
  let body: Record<string, unknown> = {}
  try { body = await res.json() } catch { /* not JSON: a proxy answer */ }
  return new ApiProblem(res.status, String(body.code ?? `http.${res.status}`), String(body.title ?? res.statusText),
    (body.errors as FieldErrorOut[] | undefined) ?? [], (body.correlationId as string | undefined) ??
    res.headers.get('X-Correlation-ID'))
}
