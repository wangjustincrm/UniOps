import { describe, expect, it } from 'vitest'
import { errorText } from '@uniops/shell'
import { clearSubmitFailure, peekSubmitFailure, rememberSubmitFailure } from './submitFailure'

describe('submit failure notice (ISS-0090, ISS-0166)', () => {
  it('carries the refusal to the draft page once', () => {
    rememberSubmitFailure('doc-1', 'Saved as a draft but not submitted: no stage')
    expect(peekSubmitFailure('doc-1')).toBe('Saved as a draft but not submitted: no stage')
    expect(peekSubmitFailure('doc-2')).toBeNull()
    clearSubmitFailure('doc-1')
    expect(peekSubmitFailure('doc-1')).toBeNull()
  })

  it('reads the server message off an error, else the fallback', () => {
    // the local errorMessage copy is gone (ISS-0350 point 11); pages call the Shell errorText
    const isError = (e: unknown) => e instanceof Error
    expect(errorText(new Error('Cannot route approval'), 'x', isError)).toBe('Cannot route approval')
    expect(errorText('boom', 'fallback', isError)).toBe('fallback')
    expect(peekSubmitFailure(undefined)).toBeNull()
  })
})
