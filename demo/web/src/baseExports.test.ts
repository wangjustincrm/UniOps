// What a module imports from @uniops/base-ui by name: the view and open requests (a link that opens a list on a view,
// or a record), the saved-view types, and the test helpers at their own subpath (@uniops/base-ui/testing), so a
// module never reaches into the package's files.
import { describe, expect, it } from 'vitest'
// eslint-disable-next-line guardrails/no-raw-open-import -- this test checks the export itself; screens use useOpenView
import { requestOpen, requestView, takeOpenRequest, takeViewRequest, type SavedView, type ViewsClient } from '@uniops/base-ui'
import * as testing from '@uniops/base-ui/testing'

describe('@uniops/base-ui exports', () => {
  it('a view or open request is taken once by name', () => {
    requestView('contacts', 'active')
    expect(takeViewRequest('contacts')).toBe('active')
    expect(takeViewRequest('contacts')).toBeUndefined()  // taken once
    requestOpen('/contacts', 7)
    expect(takeOpenRequest('/contacts')).toEqual({ id: 7 })
    expect(takeOpenRequest('/contacts')).toBeUndefined()
  })

  it('the saved-view types and the test helpers subpath', () => {
    const view: SavedView = { id: 1, resource: 'contacts', name: 'Mine', state: {} as SavedView['state'], is_default: false, sort: 0, version: 1, stale: false }
    const client: Pick<ViewsClient, 'list'> = { list: async () => [view] }
    expect(client.list).toBeTypeOf('function')
    expect(Object.keys(testing).sort()).toEqual(
      ['chooseMoreAction', 'chooseOption', 'expectNoMoreAction', 'noticeIn', 'openMoreActions', 'openTab', 'pickSuggestion'])
  })
})
