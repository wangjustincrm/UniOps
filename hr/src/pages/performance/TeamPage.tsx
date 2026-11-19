import { Alert, LoadingState, PageHeader } from '@uniops/shell'
import { useTeam } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'

/** Reviews I write or wrote, and (department manager) my department's (PR-ROL-02). */
export default function TeamPage() {
  const { data, isLoading, error } = useTeam()
  return (
    <>
      <PageHeader title="My team" description="Reviews you write, and, if you head a department, every review in it." />
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : <ReviewTable rows={data?.items} empty="No reviews for your team." showCheckpoints />}
    </>
  )
}
