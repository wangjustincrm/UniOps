import { useEffect } from 'react'
import { useParams } from 'react-router-dom'
import { useReplaceTab, LoadingState } from '@uniops/shell'
import { epmsRoutes } from '@/app/routes'

/** Courier invoices moved to the Invoices page (/invoices/:id). Old links and
 *  tabs restored from a saved session still point here; swap this tab for the
 *  invoice's own. */
export default function FreightInvoiceRedirect() {
  const { id = '' } = useParams<{ id: string }>()
  const replaceTab = useReplaceTab(epmsRoutes)
  useEffect(() => { if (id) replaceTab(`/invoices/${id}`) }, [id]) // eslint-disable-line react-hooks/exhaustive-deps
  return <LoadingState className="py-24" />
}
