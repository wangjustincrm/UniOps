import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

// ISS-0421 / PRD GR-L-001 (Qty Received must be >= 0): with one line at -1 and
// another at 5, Save sent only the line above 0 and the GR was created without
// a word. The negative check filled the on-screen list but not the list Save
// looks at. No DOM in this test setup (environment: node), so the rule is
// checked in the source.
describe('New GR refuses a negative received quantity (ISS-0421)', () => {
  const src = fs.readFileSync(path.join(__dirname, 'GrCreatePage.tsx'), 'utf8')
  const submit = src.slice(src.indexOf('const handleSubmit = async'), src.indexOf('savingRef.current = true'))

  it('Save stops when any line is below 0', () => {
    expect(submit).toMatch(/if \(l\.qty_received < 0\) errs\.push\(`qty\$\{i\}`\)/)
    expect(submit.indexOf('errs.push(`qty${i}`)')).toBeLessThan(submit.indexOf('if (errs.length > 0) return'))
  })

  it('the line is marked with a message', () => {
    expect(src).toContain('{qtyError && <span className="text-2xs text-danger-fg">Cannot be negative</span>}')
    expect(src).toContain("errors.push(`Line ${i + 1}: Received quantity cannot be negative`)")
  })
})
