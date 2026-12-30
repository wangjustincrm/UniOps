/**
 * An error → one sentence for the screen (ISS-0350 point 11). Every module uses
 * this one instead of its own errMsg / errorMessage copy (rules-guard UI-ERR-001).
 *
 * Order: a server `detail` string (axios-style `response.data.detail`), then the
 * error's own message, then a plain string, then `fallback`.
 *
 * `accept` narrows which errors may show their own text: a module whose copy
 * showed only its API errors (`err instanceof ApiError ? err.message : fallback`)
 * passes `isApiError`, so a network or programming error still shows the
 * friendly fallback, as before.
 */
/**
 * A server `detail` as one sentence. FastAPI sends a list of {loc, msg}
 * objects for a field that fails validation; put straight into an Error it
 * read "[object Object]" (ISS-0407, ISS-0420 B4). Every module turns a detail
 * into text with this one instead of its own copy (rules-guard UI-ERR-002).
 *
 * A string is shown as it is; a validation list becomes "Field: message; …";
 * an object with its own readable `message` shows that; anything else gets
 * `fallback`.
 */
export function detailText(detail: unknown, fallback: string): string {
  if (typeof detail === 'string') return detail || fallback
  if (Array.isArray(detail)) {
    const lines = detail.flatMap((d: { loc?: unknown[]; msg?: unknown } | null) => {
      if (typeof d?.msg !== 'string') return []
      const msg = d.msg.replace(/^Value error, /, '')
      const field = Array.isArray(d.loc) ? d.loc.filter((p) => typeof p === 'string' && p !== 'body').pop() : undefined
      const label = typeof field === 'string' ? field.replace(/_/g, ' ') : ''
      return [label ? `${label[0].toUpperCase()}${label.slice(1)}: ${msg}` : msg]
    })
    return lines.join('; ') || fallback
  }
  if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
    return (detail as { message: string }).message || fallback
  }
  return fallback
}

/**
 * What a user reads when the server failed (5xx), did not answer in time or
 * could not be reached (ISS-0452 C). One sentence for every module: never an
 * address, a service name or a command to run. The action may still have gone
 * through (a slow answer), so the user is told to refresh before retrying.
 */
export const SERVER_TROUBLE_TEXT =
  'The server could not complete this just now. Refresh to see whether it went through, then try again; ' +
  'if it keeps happening, contact your system administrator.'

/** Put after a service's own 503 sentence: the user cannot fix it themselves. */
export const ASK_ADMIN_TEXT = 'Contact your system administrator.'

/**
 * A 503 whose `detail` is a plain sentence the service wrote on purpose
 * ("NC connection is not configured", "WMS connection is not configured")
 * is shown, followed by ASK_ADMIN_TEXT, instead of SERVER_TROUBLE_TEXT, so
 * the user can tell the administrator what is missing (Cassie 23/12/2026,
 * ISS-0452 C). Anything that looks like technical text (an address, a port,
 * a path, a file, a stack trace, a command, more than one line or a long
 * text) still gives SERVER_TROUBLE_TEXT. Other 5xx always do.
 */
const TECHNICAL_TEXT = /https?:|www\.|\b\d{1,3}(?:\.\d{1,3}){3}\b|:\d{2,5}\b|[\\/][\w.-]+[\\/]|\.(?:py|sh|js|ts|sql|log)\b|traceback|exception|errno|stack|sqlalchemy|psycopg|asyncpg|httpx|connect(?:ion)? refused|[{}<>=`$;]|\brun:/i

function serviceSentence(text: unknown): string | null {
  if (typeof text !== 'string') return null
  const t = text.trim()
  if (!t || t.length > 160 || /[\r\n]/.test(t) || TECHNICAL_TEXT.test(t)) return null
  return `${/[.!?]$/.test(t) ? t : `${t}.`} ${ASK_ADMIN_TEXT}`
}

/** Added to the server's own sentence on a 409 (ISS-0452 C). */
export const CHANGED_BY_OTHERS_TEXT = 'This record was changed by someone else. Refresh to see the latest.'

/** The HTTP status an error carries: `status` (module ApiError / fetch
 *  clients), `response.status` (axios style) or `statusCode`. */
export function errorStatus(e: unknown): number | undefined {
  if (!e || typeof e !== 'object') return undefined
  const anyE = e as { status?: unknown; statusCode?: unknown; response?: { status?: unknown } }
  for (const s of [anyE.status, anyE.response?.status, anyE.statusCode]) {
    if (typeof s === 'number' && Number.isFinite(s)) return s
  }
  return undefined
}

/** A request that never got an answer: network down, aborted, timed out. */
function isNoAnswer(e: unknown): boolean {
  if (!e || typeof e !== 'object') return false
  const anyE = e as { name?: unknown; message?: unknown; code?: unknown; status?: unknown }
  if (anyE.status === 0) return true
  if (anyE.name === 'AbortError' || anyE.name === 'TimeoutError') return true
  if (anyE.code === 'ECONNABORTED' || anyE.code === 'ERR_NETWORK' || anyE.code === 'ETIMEDOUT') return true
  return e instanceof TypeError && typeof anyE.message === 'string'
    && /failed to fetch|networkerror|load failed|network request failed/i.test(anyE.message)
}

/** A 409 that gives no reason: empty, the caller's own fallback, or only a
 *  bare word such as "Conflict" or "Request failed with status code 409". */
const BARE_CONFLICT = /^(?:conflict|error|failed|409|(?:http |status )?409(?: conflict)?|request failed(?: with status(?: code)? 409)?)[.!]?$/i

/** A 409 with no reason of its own reads CHANGED_BY_OTHERS_TEXT. A 409 the
 *  server explains ("Already submitted", "This budget plan cannot be approved
 *  while it is Approved") is shown as the server wrote it: most 409s are a
 *  state refusal, and "changed by someone else" was wrong under them
 *  (ISS-0458, Cassie 29/12/2026). */
function withConflictLine(text: string, fallback: string): string {
  const t = text.trim()
  if (!t || t === fallback.trim() || BARE_CONFLICT.test(t)) return CHANGED_BY_OTHERS_TEXT
  return text
}

/**
 * The Error a module API client throws for a failed response (ISS-0452 C):
 *   - 4xx: the server's own sentence (`detailText`); a 409 with no reason
 *     reads the "changed by someone else" line instead (ISS-0458);
 *   - a 503 with a plain service sentence: that sentence + ASK_ADMIN_TEXT;
 *   - other 5xx, or status 0 (no answer): SERVER_TROUBLE_TEXT — the server's text,
 *     which can carry addresses and commands, stays in `detail` for logs.
 * The HTTP status always rides along as `status`, so a caller can tell a
 * refusal (403 / 404 / 409 / 422) from a failure.
 */
export function httpError(status: number, detail: unknown, fallback: string): Error & { status: number; detail: unknown } {
  let message: string
  if (status === 503) message = serviceSentence(detail) ?? SERVER_TROUBLE_TEXT
  else if (status === 0 || status >= 500) message = SERVER_TROUBLE_TEXT
  else {
    message = detailText(detail, fallback)
    if (status === 409) message = withConflictLine(message, fallback)
  }
  return Object.assign(new Error(message), { status, detail })
}

/** The Error for a request that got no answer at all (fetch rejected). */
export function noAnswerError(cause?: unknown): Error & { status: number; detail: unknown } {
  return Object.assign(new Error(SERVER_TROUBLE_TEXT), { status: 0, detail: cause })
}

export function errorText(e: unknown, fallback: string, accept?: (e: unknown) => boolean): string {
  const status = errorStatus(e)
  // A 503 with a plain sentence from the service: that sentence (see serviceSentence).
  if (status === 503 && e && typeof e === 'object') {
    const anyE = e as { response?: { data?: { detail?: unknown } }; detail?: unknown; message?: unknown }
    for (const t of [anyE.response?.data?.detail, anyE.detail, anyE.message]) {
      if (t === SERVER_TROUBLE_TEXT) break
      if (typeof t === 'string' && t.endsWith(ASK_ADMIN_TEXT)) return t
      const shown = serviceSentence(t)
      if (shown) return shown
    }
  }
  // Other 5xx / no answer: the one standard sentence, whoever threw it.
  if ((status !== undefined && status >= 500) || isNoAnswer(e)) return SERVER_TROUBLE_TEXT
  if (accept && !accept(e)) return fallback
  let text = fallback
  if (e && typeof e === 'object') {
    const anyE = e as { response?: { data?: { detail?: unknown } }; message?: unknown }
    const detail = anyE.response?.data?.detail
    const fromDetail = detail != null ? detailText(detail, '') : ''
    if (fromDetail) text = fromDetail
    else if (typeof anyE.message === 'string' && anyE.message) text = anyE.message
  } else if (typeof e === 'string' && e) text = e
  return status === 409 ? withConflictLine(text, fallback) : text
}
