import { useState } from 'react'
import { Alert, LoadingState, PageHeader, Segmented } from '@uniops/shell'
import { useTeam } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'

type View = 'review' | 'dept' | 'overdue'

const EMPTY: Record<View, string> = {
  review: 'You have no reviews to write.',
  dept: 'No reviews in your department.',
  overdue: 'No overdue reviews in your department.',
}

/** Reviews I write or wrote, and (department manager) my department's, and of
 * those the overdue ones (PR-ROL-02, PR-TRK-05). /performance/team/overdue
 * opens on the overdue ones: the department manager's weekly task links there. */
export default function TeamPage({ initial = 'review' }: { initial?: View }) {
  const { data, isLoading, error } = useTeam()
  const mine = (data?.items ?? []).filter((r) => r.as_reviewer)
  const dept = (data?.items ?? []).filter((r) => r.as_dept_manager)
  const late = dept.filter((r) => r.overdue)
  const [view, setView] = useState<View>(initial)
  const showTabs = dept.length > 0 || initial === 'overdue'
  const shown: View = showTabs ? view : 'review'
  const rows = shown === 'dept' ? dept : shown === 'overdue' ? late : mine
  return (
    <>
      <PageHeader title="My team" description="Reviews you write, and, if you head a department, every review in it." />
      {showTabs && (
        <Segmented className="mb-3" size="md" value={view} onChange={setView}
          items={[
            { key: 'review', label: `I review (${mine.length})` },
            { key: 'dept', label: `My department (${dept.length})` },
            { key: 'overdue', label: `Overdue in my department (${late.length})` },
          ]} />
      )}
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : <ReviewTable rows={rows} showCheckpoints empty={EMPTY[shown]} />}
    </>
  )
}
