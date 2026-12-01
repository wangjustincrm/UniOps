/**
 * Where a task from the Portal's inbox opens.
 *
 * ★ Round 7, TC-03: the Portal kept its own list of where Safety documents
 * live and covered three of them; every other Safety task — a session to run,
 * a policy to sign — went to a page that does not exist. The Portal now sends
 * every Safety task here, and Safety answers where it belongs, from the same
 * table its own My Actions uses.
 */
import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, ApiError } from '@/lib/api'
import { useRetargetTab } from '@/hooks/useRetargetTab'

export default function TaskRedirectPage() {
  const { id = '' } = useParams()
  const navigate = useNavigate()
  const retarget = useRetargetTab()
  const where = useQuery({
    queryKey: ['task-path', id],
    queryFn: () => api.get<{ path: string }>(`/api/v1/actions/tasks/${encodeURIComponent(id)}/open`),
    enabled: Boolean(id),
    retry: false,
  })

  // ★ UAT 18: "I am taken to the list of safety equipment and not the specific
  // piece of equipment". The register is a static tab told what to show by its
  // query; already open, the shell only focused it and it kept showing the
  // last item (or the whole list). Moved to the link first, as a QR scan does.
  useEffect(() => {
    if (where.data) {
      retarget(where.data.path)
      navigate(where.data.path, { replace: true })
    }
  }, [where.data, navigate, retarget])

  if (where.error) {
    return (
      <div className="p-6 text-center text-sm text-neutral-600">
        <p>{where.error instanceof ApiError && where.error.status === 404
          ? 'This task is no longer in Safety.'
          : 'The task could not be opened.'}</p>
        <Link to="/actions/mine" className="mt-2 inline-block font-semibold text-primary-700 hover:underline">
          Go to My actions
        </Link>
      </div>
    )
  }
  return <p className="p-6 text-center text-sm text-neutral-500">Opening the task…</p>
}
