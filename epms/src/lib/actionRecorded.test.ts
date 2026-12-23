import { beforeEach, describe, expect, it, vi } from 'vitest'
import { actionRecordedText, recordedAction, recordedNumber, rememberActionRecorded } from './actionRecorded'

describe('action recorded (ISS-0387)', () => {
  beforeEach(() => {
    const store = new Map<string, string>()
    vi.stubGlobal('sessionStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, v) },
    })
  })
  it('says what was recorded', () => {
    expect(actionRecordedText('approve', 'PR-1')).toBe('Your approval of PR-1 was recorded.')
    expect(actionRecordedText('return', 'PR-1')).toBe('Your return for revision of PR-1 was recorded.')
  })
  it('survives for the session, per document', () => {
    rememberActionRecorded('a', 'Your approval of PR-1 was recorded.')
    expect(recordedAction('a')).toBe('Your approval of PR-1 was recorded.')
    expect(recordedAction('b')).toBeNull()
    expect(recordedAction(undefined)).toBeNull()
  })
  it('keeps the number for the tab title, never the id (ISS-0452)', () => {
    rememberActionRecorded('d5e31cef-0000', 'Your approval of PR-20261218-0003 was recorded.', 'PR-20261218-0003')
    expect(recordedNumber('d5e31cef-0000')).toBe('PR-20261218-0003')
    expect(recordedNumber('other')).toBeNull()
  })
})
