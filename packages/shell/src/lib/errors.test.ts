import { describe, expect, it } from 'vitest'
import { detailText, errorText } from './errors'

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
    expect(errorText(new TypeError('Failed to fetch'), 'Could not save', isApi)).toBe('Could not save')
  })
})
