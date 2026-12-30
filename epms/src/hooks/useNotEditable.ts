import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { NOT_EDITABLE_NOTICE, isEditableStatus, notEditablePath } from '@/lib/notEditable'

/** Edit page side: once the document has loaded and is not editable, replace
 *  the Edit tab with the detail page (PRD §3.2.2 Guard, PA-EDIT-001). Decided
 *  on the status the page OPENED with: Submit itself moves the document out of
 *  draft just before the page leaves, and that must not count as "not
 *  editable". Returns true while the page is leaving. */
export function useNotEditableRedirect(
  status: string | undefined,
  detailPath: string,
  replaceTab: (toPath: string) => void,
): boolean {
  const [openedWith, setOpenedWith] = useState<string | undefined>(undefined)
  if (openedWith === undefined && status !== undefined) setOpenedWith(status)
  const refused = openedWith !== undefined && !isEditableStatus(openedWith)
  useEffect(() => {
    if (refused) replaceTab(notEditablePath(detailPath))
  }, [refused, detailPath, replaceTab])
  return refused
}

/** Detail page side: true when the page was opened from a refused Edit. The
 *  flag is taken off the URL at once (so a reload or a later visit to the tab
 *  does not repeat it); the notice stays for this page instance. */
export function useNotEditableNotice(): boolean {
  const [searchParams, setSearchParams] = useSearchParams()
  const flagged = searchParams.get('notice') === NOT_EDITABLE_NOTICE
  const [shown, setShown] = useState(flagged)
  if (flagged && !shown) setShown(true)
  useEffect(() => {
    if (!flagged) return
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev)
      next.delete('notice')
      return next
    }, { replace: true })
  }, [flagged, setSearchParams])
  return shown
}
