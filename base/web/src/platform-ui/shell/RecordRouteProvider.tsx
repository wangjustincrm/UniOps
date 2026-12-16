import type { ReactNode } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { RecordRouteContext, type RecordAddress, type RecordRoute } from '../patterns/recordRoute'

/** Given by the shell around a page declared with `record`: reads the address there (inside the router). */
export function RecordRouteProvider({ route, children }: { route: RecordRoute; children: ReactNode }) {
  const params = useParams()
  const navigate = useNavigate()
  const { search } = useLocation()
  const value: RecordAddress = {
    id: params[route.param] || undefined,
    go: (id) => navigate(`${route.base}${id === null ? '' : `/${encodeURIComponent(String(id))}`}${search}`),
  }
  return <RecordRouteContext.Provider value={value}>{children}</RecordRouteContext.Provider>
}
