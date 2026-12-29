import { describe, expect, it } from 'vitest'
import { gatePages, missingKey, navOf, type ShellPage } from './pages'

// A page that needs two keys (`permission` and `alsoNeeds`): listed and opened only with every one; the reason given is
// the first key missing. Each refusal beside its admission.

const REPORT: ShellPage = { path: '/report', label: 'Report', permission: 'a.manage', alsoNeeds: ['b.manage'], element: 'report' }
const PLAIN: ShellPage = { path: '/plain', label: 'Plain', permission: 'a.manage', element: 'plain' }
const can = (held: string[]) => (k: string) => held.includes(k)

describe('a page with alsoNeeds', () => {
  it('is listed only with both keys', () => {
    expect(navOf([REPORT, PLAIN], can(['a.manage'])).map((e) => e.label)).toEqual(['Plain'])               // deny: one key
    expect(navOf([REPORT, PLAIN], can(['b.manage'])).map((e) => e.label)).toEqual([])                       // deny: the other
    expect(navOf([REPORT, PLAIN], can(['a.manage', 'b.manage'])).map((e) => e.label)).toEqual(['Report', 'Plain'])  // admit
  })

  it('opened by its address with one key, shows the refusal in its place', () => {
    const [gated] = gatePages([REPORT], can(['a.manage']), () => 'refused')
    expect(gated.element).toBe('refused')
    expect(gatePages([REPORT], can(['a.manage', 'b.manage']), () => 'refused')[0].element).toBe('report')
  })

  it('names the first key missing, for the reason', () => {
    expect(missingKey(REPORT, can([]))).toBe('a.manage')
    expect(missingKey(REPORT, can(['a.manage']))).toBe('b.manage')
    expect(missingKey(REPORT, can(['a.manage', 'b.manage']))).toBeNull()
    expect(missingKey({}, can([]))).toBeNull()   // no key: anyone signed in
  })

  it('a key held elsewhere (a network zone) lists it disabled with that reason', () => {
    const entries = navOf([REPORT], can(['a.manage']), (k) => (k === 'b.manage' ? 'only from the office' : null))
    expect(entries).toEqual([expect.objectContaining({ label: 'Report', disabledReason: 'only from the office' })])
  })
})
