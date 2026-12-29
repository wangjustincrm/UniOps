import { describe, expect, it } from 'vitest'
import { ASK_ADMIN_TEXT, CHANGED_BY_OTHERS_TEXT, SERVER_TROUBLE_TEXT, detailText, errorStatus, errorText, httpError, noAnswerError } from './errors'

class ApiError extends Error {}

describe('errorText (ISS-0350 point 11)', () => {
  it('prefers a server detail, then the message, then a string, then the fallback', () => {
    expect(errorText({ response: { data: { detail: 'Vendor is blocked' } }, message: 'Request failed' }, 'fb')).toBe('Vendor is blocked')
    expect(errorText(new Error('Boom'), 'fb')).toBe('Boom')
    expect(errorText('Plain text', 'fb')).toBe('Plain text')
    expect(errorText(new Error(''), 'fb')).toBe('fb')
    expect(errorText(null, 'fb')).toBe('fb')
  })

  it('a FastAPI 422 list or an object detail reads as text, never [object Object] (ISS-0420 B4)', () => {
    const list = [
      { loc: ['body', 'visitor_name'], msg: 'Field required', type: 'missing' },
      { loc: ['body', 'code'], msg: 'Value error, Code must be letters or digits', type: 'value_error' },
    ]
    expect(detailText(list, 'fb')).toBe('Visitor name: Field required; Code: Code must be letters or digits')
    expect(detailText([{ msg: 'Bad input' }], 'fb')).toBe('Bad input')
    expect(detailText({ conflict: {}, message: 'Post is taken' }, 'fb')).toBe('Post is taken')
    expect(detailText('Vendor is blocked', 'fb')).toBe('Vendor is blocked')
    expect(detailText('', 'fb')).toBe('fb')
    expect(detailText([], 'fb')).toBe('fb')
    expect(detailText({ x: 1 }, 'fb')).toBe('fb')
    expect(detailText(undefined, 'fb')).toBe('fb')
    expect(errorText({ response: { data: { detail: list } }, message: 'Request failed' }, 'fb')).toBe('Visitor name: Field required; Code: Code must be letters or digits')
  })

  it('with accept, only accepted errors show their own text', () => {
    const isApi = (e: unknown) => e instanceof ApiError
    expect(errorText(new ApiError('Week is locked'), 'Could not save', isApi)).toBe('Week is locked')
    expect(errorText(new Error('internal bug'), 'Could not save', isApi)).toBe('Could not save')
  })
})

describe('server trouble and refusals (ISS-0452 C)', () => {
  it('5xx and no answer read as the one standard sentence, never the server text', () => {
    const e = httpError(502, 'Approval Engine unreachable at http://approval-api:8003. Run: ./check-health.sh', 'fb')
    expect(e.message).toBe(SERVER_TROUBLE_TEXT)
    expect(e.status).toBe(502)
    expect(String(e.detail)).toContain('check-health')
    expect(errorText(e, 'fb')).toBe(SERVER_TROUBLE_TEXT)
    expect(errorText({ status: 503, message: 'NC down at 10.0.0.1' }, 'fb')).toBe(SERVER_TROUBLE_TEXT)
    expect(errorText({ response: { status: 500, data: { detail: 'Traceback' } } }, 'fb')).toBe(SERVER_TROUBLE_TEXT)
    expect(errorText(new TypeError('Failed to fetch'), 'fb')).toBe(SERVER_TROUBLE_TEXT)
    expect(errorText(noAnswerError(), 'fb')).toBe(SERVER_TROUBLE_TEXT)
    expect(SERVER_TROUBLE_TEXT).not.toMatch(/https?:|\.sh|run:/i)
  })

  it('4xx keeps the server sentence; only a 409 with no reason reads the changed-by-someone line', () => {
    expect(httpError(422, 'Amount must be positive', 'fb').message).toBe('Amount must be positive')
    expect(httpError(404, undefined, 'Not found').message).toBe('Not found')
    // ISS-0458: a 409 the server explains is a state refusal, shown as it is.
    const c = httpError(409, 'This PA cannot be approved while it is Approved.', 'fb')
    expect(c.message).toBe('This PA cannot be approved while it is Approved.')
    expect(errorText(c, 'fb')).toBe(c.message)
    expect(errorText({ status: 409, message: 'Already submitted.' }, 'fb')).toBe('Already submitted.')
    expect(httpError(409, 'Vendor code already exists', 'fb').message).toBe('Vendor code already exists')
    // A 409 with no reason of its own says why.
    expect(httpError(409, undefined, 'Could not approve').message).toBe(CHANGED_BY_OTHERS_TEXT)
    expect(httpError(409, '', 'fb').message).toBe(CHANGED_BY_OTHERS_TEXT)
    expect(httpError(409, 'Conflict', 'fb').message).toBe(CHANGED_BY_OTHERS_TEXT)
    expect(errorText({ status: 409, message: 'Request failed with status code 409' }, 'fb')).toBe(CHANGED_BY_OTHERS_TEXT)
    expect(errorText({ status: 409 }, 'Save failed')).toBe(CHANGED_BY_OTHERS_TEXT)
    // A server sentence that already says to refresh is not told twice.
    const moved = 'This AGR has already moved past the step you acted on, refresh the page to see where it is now.'
    expect(httpError(409, moved, 'fb').message).toBe(moved)
  })

  it('errorStatus reads status, response.status or statusCode', () => {
    expect(errorStatus({ status: 404 })).toBe(404)
    expect(errorStatus({ response: { status: 409 } })).toBe(409)
    expect(errorStatus({ statusCode: 422 })).toBe(422)
    expect(errorStatus(new Error('x'))).toBeUndefined()
  })
})

describe('503 with a service sentence (Cassie 23/12/2026)', () => {
  it('shows a plain sentence the service wrote, with the admin line', () => {
    const want = `NC connection is not configured. ${ASK_ADMIN_TEXT}`
    expect(httpError(503, 'NC connection is not configured', 'fb').message).toBe(want)
    expect(errorText(httpError(503, 'NC connection is not configured', 'fb'), 'fb')).toBe(want)
    expect(errorText({ response: { status: 503, data: { detail: 'WMS connection is not configured' } } }, 'fb'))
      .toBe(`WMS connection is not configured. ${ASK_ADMIN_TEXT}`)
    expect(errorText({ status: 503, message: 'The assistant could not be reached just now' }, 'fb'))
      .toBe(`The assistant could not be reached just now. ${ASK_ADMIN_TEXT}`)
  })
  it('keeps the standard sentence for technical 503 texts and other 5xx', () => {
    for (const d of ['NC down at 10.0.0.1', 'connect to http://nc:8080 failed', 'full reload requires confirm="YES"',
      'Traceback (most recent call last)', 'line one\nline two', 'x'.repeat(200), 'see /srv/app/run.py', '']) {
      expect(httpError(503, d, 'fb').message).toBe(SERVER_TROUBLE_TEXT)
      expect(errorText({ status: 503, message: d }, 'fb')).toBe(SERVER_TROUBLE_TEXT)
    }
    expect(httpError(500, 'NC connection is not configured', 'fb').message).toBe(SERVER_TROUBLE_TEXT)
    expect(httpError(502, 'NC connection is not configured', 'fb').message).toBe(SERVER_TROUBLE_TEXT)
    expect(errorText(noAnswerError(), 'fb')).toBe(SERVER_TROUBLE_TEXT)
  })
})
