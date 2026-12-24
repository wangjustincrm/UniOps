import { useMemo, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { RecordNavContext, type RecordNav } from '@/platform-ui'
import { hrefOf } from './recordTypes'

/** For tests of a page's references: the app's own addresses (recordTypes), a click goes there; every type readable.
 *  The real one (RecordNavProvider) needs the shell's tabs. */
export function TestRecordNav({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  const nav = useMemo<RecordNav>(() => ({
    href: hrefOf, open: (r) => { const h = hrefOf(r); if (h) navigate(h) }, isOpen: () => false, subscribe: () => () => {}, readable: () => true,
  }), [navigate])
  return <RecordNavContext.Provider value={nav}>{children}</RecordNavContext.Provider>
}
