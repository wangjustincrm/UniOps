import { Alert, LoadingState, PageHeader } from '@uniops/shell'
import { useMine } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'

/** PR-TRK-06: my own reviews, employee-visible parts only. */
export default function MyReviewsPage() {
  const { data, isLoading, error } = useMine()
  return (
    <>
      <PageHeader title="My reviews" description="Your own performance reviews. A review shows its content once your supervisor has shared it with you." />
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : <ReviewTable rows={data?.items} empty="You have no reviews yet." showReviewer />}
    </>
  )
}
