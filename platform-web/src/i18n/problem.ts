// What a failed request says to the user: the server's code as a message, with the reference to quote.
import { ApiProblem, ClientRefusal } from '../transport/send'
import type { useT } from './messages'

export function problemText(t: ReturnType<typeof useT>, e: unknown): string {
  if (e instanceof ApiProblem) return `${t(`error.${e.code}`)}${e.correlationId ? ` (${t('platform.reference')}: ${e.correlationId})` : ''}`
  if (e instanceof ClientRefusal) return t(`error.${e.code}`)
  return t('error.client.network')
}
