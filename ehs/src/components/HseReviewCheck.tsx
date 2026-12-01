/**
 * HSE's review of a record, on the record.
 *
 * ★ UAT 18: "on the HSE my actions, there are many hazards and safety
 * equipment reviews that are required however there is no means to indicate
 * on those forms whether or not the HSE review has been completed ... create a
 * checkbox indicating the HSE review has been completed which will remove it
 * from the HSE my actions register."
 *
 * The review is the one asked for when the last corrective action on the
 * record closes (Round 12, Q5). Ticking this is the same as Reviewed on My
 * Actions: the task closes with who and when, and the record's History of
 * changes says so. Only HSE sees the box; everybody who can open the record
 * sees the last review recorded.
 *
 * ★ UAT 19, TC-09: "while not a checkbox, the reviewed button on the my
 * actions does the same thing." The box was only shown while a review was
 * asked for. HSE sees it on every hazard and safety equipment item now,
 * unticked when nothing is asked, and ticking it records a review the same way
 * (on a hazard whose corrective actions are all done, that closes it).
 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckCircle2 } from 'lucide-react'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { ErrorNote } from '@/components/ui'

interface ReviewState {
  asked: boolean
  reviewed_at: string | null
  reviewed_by_name: string | null
  may_mark: boolean
}

export function HseReviewCheck({ docType, docId, className = '' }: {
  /** The task document type: `ehs_haz` (a hazard) or `ehs_asset` (a safety item). */
  docType: 'ehs_haz' | 'ehs_asset'
  docId: string
  className?: string
}) {
  const queryClient = useQueryClient()
  const key = ['hse-review', docType, docId]
  const state = useQuery({
    queryKey: key,
    queryFn: () => api.get<ReviewState>(`/api/v1/actions/reviews/${docType}/${docId}`),
  })
  const mark = useMutation({
    mutationFn: () => api.post<ReviewState>(`/api/v1/actions/reviews/${docType}/${docId}`),
    onSuccess: (next) => {
      queryClient.setQueryData(key, next)
      queryClient.invalidateQueries({ queryKey: ['actions', 'mine', 'tasks'] })
      queryClient.invalidateQueries({ queryKey: ['change-log'] })
      // ★ Round 19: the review may have closed the hazard.
      if (docType === 'ehs_haz') {
        queryClient.invalidateQueries({ queryKey: ['hazard', docId] })
        queryClient.invalidateQueries({ queryKey: ['hazards'] })
      }
    },
  })
  const s = state.data
  if (!s || (!s.may_mark && !s.asked && !s.reviewed_at)) return null

  return (
    <div className={`rounded-lg border border-neutral-200 bg-white px-3 py-2 ${className}`}>
      {s.may_mark && (
        <label className="flex min-h-[40px] items-center gap-2 text-sm font-medium text-neutral-800">
          <input type="checkbox" className="h-4 w-4" checked={false} disabled={mark.isPending}
                 onChange={(e) => { if (e.target.checked && !mark.isPending) mark.mutate() }} />
          HSE review completed
          <span className="text-xs font-normal text-neutral-500">
            {s.asked
              ? '— every corrective action on this is closed; ticking it takes the review off My Actions.'
              : '— no review is asked for; ticking it records one now.'}
          </span>
        </label>
      )}
      {s.asked && !s.may_mark && (
        <p className="text-xs text-neutral-600">Waiting for HSE's review — every corrective action on this is closed.</p>
      )}
      {s.reviewed_at && (!s.asked || s.may_mark) && (
        <p className="flex items-center gap-1.5 text-xs text-success-700">
          <CheckCircle2 className="h-3.5 w-3.5" aria-hidden />
          {s.may_mark ? 'Last HSE review' : 'HSE review completed'}{s.reviewed_by_name && ` by ${s.reviewed_by_name}`} on {formatDateTime(s.reviewed_at)}
        </p>
      )}
      <ErrorNote error={mark.error} />
    </div>
  )
}
