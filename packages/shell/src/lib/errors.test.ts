import { describe, expect, it } from 'vitest'
import { errorText } from './errors'

class ApiError extends Error {}

describe('errorText (ISS-0350 point 11)', () => {
  it('prefers a server detail, then the message, then a string, then the fallback', () => {
    expect(errorText({ response: { data: { detail: 'Vendor is blocked' } }, message: 'Request failed' }, 'fb')).toBe('Vendor is blocked')
    expect(errorText(new Error('Boom'), 'fb')).toBe('Boom')
    expect(errorText('Plain text', 'fb')).toBe('Plain text')
    expect(errorText(new Error(''), 'fb')).toBe('fb')
    expect(errorText(null, 'fb')).toBe('fb')
  })

  it('with accept, only accepted errors show their own text', () => {
    const isApi = (e: unknown) => e instanceof ApiError
    expect(errorText(new ApiError('Week is locked'), 'Could not save', isApi)).toBe('Week is locked')
    expect(errorText(new TypeError('Failed to fetch'), 'Could not save', isApi)).toBe('Could not save')
  })
})
