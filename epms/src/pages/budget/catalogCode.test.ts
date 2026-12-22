import { describe, expect, it } from 'vitest'
import { CODE_PATTERN } from './catalogCode'

// ISS-0420: the browser checks `pattern` as ^(?:…)$ with the v flag. An invalid
// pattern there is ignored, which let "A B", "中文" and "#" through to a 422.
const browserCheck = () => new RegExp(`^(?:${CODE_PATTERN})$`, 'v')

describe('budget catalog code pattern', () => {
  it('compiles the way the browser compiles it', () => {
    expect(browserCheck).not.toThrow()
  })
  it('accepts what budget-api accepts and refuses the rest', () => {
    const re = browserCheck()
    for (const ok of ['MKT', 'MKT-001', 'a_b', '9']) expect(re.test(ok)).toBe(true)
    for (const bad of ['A B', '中文', 'MKT#1', '', 'A.B']) expect(re.test(bad)).toBe(false)
  })
})
