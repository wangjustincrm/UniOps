import { useState } from 'react'
import { Alert, LoadingState, PageHeader, Segmented } from '@uniops/shell'
import { useTeam } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'

/** Reviews I write or wrote, and (department manager) my department's (PR-ROL-02, PR-TRK-05). */
export default function TeamPage() {
  const { data, isLoading, error } = useTeam()
  const mine = (data?.items ?? []).filter((r) => r.as_reviewer)
  const dept = (data?.items ?? []).filter((r) => r.as_dept_manager)
  const [tab, setTab] = useState<'review' | 'dept'>('review')
  const showTabs = dept.length > 0
  return (
    <>
      <PageHeader title="My team" description="Reviews you write, and, if you head a department, every review in it." />
      {showTabs && (
        <Segmented className="mb-3" size="md" value={tab} onChange={setTab}
          items={[{ key: 'review', label: `I review (${mine.length})` }, { key: 'dept', label: `My department (${dept.length})` }]} />
      )}
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : (
        <ReviewTable rows={showTabs && tab === 'dept' ? dept : mine} showCheckpoints
          empty={tab === 'dept' ? 'No reviews in your department.' : 'You have no reviews to write.'} />
      )}
    </>
  )
}
