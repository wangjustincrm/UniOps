// One user intent = one `Idempotency-Key` (contract §8.1). Pressing Save twice, or Save again after the answer was
// lost on the network, sends the same key: the server does it once and answers the repeat with the first result.
// A refused request stores nothing on the server, so the corrected resend keeps the key too. The key is renewed after
// a success (the next Save is a new intent) and when the server says it belonged to another request.
import { useMemo, useRef } from 'react'

import { ApiProblem, newIntentKey } from '../transport/send'

export interface IntentKey {
  /** The key of the intent in progress, made on first use. */
  readonly current: () => string
  /** Call with the outcome: a success, or a refusal that says the key is spent, starts a new intent. */
  readonly settled: (error?: unknown) => void
}

export function useIntentKey(): IntentKey {
  const key = useRef<string | null>(null)
  return useMemo(() => ({
    current: () => (key.current ??= newIntentKey()),
    settled: (error?: unknown) => {
      if (error === undefined || (error instanceof ApiProblem && error.code === 'idempotency.key_reused')) key.current = null
    },
  }), [])
}
