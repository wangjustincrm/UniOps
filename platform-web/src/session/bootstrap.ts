// The session's bootstrap reader (FE §4.2.1; review of f92591c4).
//
// The generator recognises the one operation whose `x-platform-op.op` is `app_config` and emits
// `defineBootstrap(<that operation>)`, at the document's own path, so the API prefix is the backend's. Only a reader
// made here can hand an `X-Actor` tag to the `SessionStore` (it checks the brand); ordinary requests (`send`) have no
// option that reports or adopts a tag, and the fence itself is not part of the package's public entry.
//
// What this guarantees, and what it does not: `defineBootstrap` is not on the public entry (`@platform/web`); the
// generated client imports it from `@platform/web/generated`, a subpath for generated code only. So an app cannot
// get a bootstrap reader by accident. The library accepts only an authenticated GET without path parameters whose path
// ends in `/app-config`; the generator pins the exact `<prefix>/app-config` from the backend's document. A
// hand-written import of the subpath with a hand-written operation is still possible in JavaScript: that is a
// deliberate act, caught by review, not something the library can prevent.
import { ClientRefusal, sendBootstrap, type OperationLike, type SendOptions } from '../transport/send'

export interface Bootstrapped<C> {
  readonly config: C
  readonly actorTag: string
}

export type BootstrapReader<C> = (options?: SendOptions) => Promise<Bootstrapped<C>>

const readers = new WeakSet<object>()

export function defineBootstrap<C>(op: OperationLike): BootstrapReader<C> {
  if (op.kind !== 'app_config' || op.method !== 'GET' || op.routeClass !== 'authenticated' || op.path.includes('{') ||
    !op.path.endsWith('/app-config')) {
    throw new ClientRefusal('client.bootstrap_operation_invalid')
  }
  const reader: BootstrapReader<C> = async (options = {}) => {
    const { body, tag } = await sendBootstrap<C>(op, { background: options.background, signal: options.signal,
      correlationId: options.correlationId })
    return { config: body, actorTag: tag }
  }
  readers.add(reader)
  return reader
}

export function isBootstrapReader(value: unknown): boolean {
  return typeof value === 'function' && readers.has(value)
}
