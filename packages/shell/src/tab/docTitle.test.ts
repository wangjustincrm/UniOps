import { docTabTitle, loadingTitle } from './docTitle'

describe('document tab titles (ISS-0452)', () => {
  it('route title: the kind and Loading…, no parameter', () => {
    expect(loadingTitle('PR')).toBe('PR · Loading…')
  })
  it('the number once found, a readable title otherwise', () => {
    expect(docTabTitle('PR', { loading: true, found: false })).toBeUndefined()
    expect(docTabTitle('PR', { loading: false, found: true, number: 'PR-20261218-0003' })).toBe('PR-20261218-0003')
    expect(docTabTitle('PO', { loading: false, found: true, number: 'PO-1', prefix: 'Edit ' })).toBe('Edit PO-1')
    expect(docTabTitle('PA', { loading: false, found: true, number: null })).toBe('PA (no number)')
    expect(docTabTitle('Visit', { loading: false, found: false })).toBe('Visit not found')
  })
})
