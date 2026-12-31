/** Release switch gate (VMS Admin → Invitations): the page shows only when the
 *  feature is open for the logged-in user; otherwise the normal not-found
 *  state, as if the page did not exist. The server answers 404 as well. */
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, ArrowLeft } from 'lucide-react'
import { Spinner } from '@uniops/shell'
import { useFeatures, type Features } from '@/services/api'

export function FeatureGate({ feature, children }: { feature: keyof Features; children: ReactNode }) {
  const { data, isLoading } = useFeatures()
  if (isLoading) return <div className="flex justify-center py-16"><Spinner /></div>
  if (!data?.[feature]) {
    return (
      <div className="rounded-md border border-danger-line bg-danger-soft p-4 text-sm text-danger-fg">
        <p className="flex items-center gap-2 font-medium">
          <AlertCircle className="h-4 w-4" />
          Not found
        </p>
        <Link to="/" className="mt-2 inline-flex items-center gap-1 text-xs text-danger-fg hover:underline">
          <ArrowLeft className="h-3 w-3" />
          Back to today's visits
        </Link>
      </div>
    )
  }
  return <>{children}</>
}
