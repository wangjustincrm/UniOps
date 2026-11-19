import { Alert, LoadingState, PageHeader } from '@uniops/shell'
import { useTodo } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'

/** PR-TRK-04: everything waiting on me as a reviewer (or on HR, for HR). */
export default function TodoPage() {
  const { data, isLoading, error } = useTodo()
  return (
    <>
      <PageHeader title="To do" description="Reviews waiting on you: assessments to write, reviews to share, signed copies to upload." />
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : <ReviewTable rows={data?.items} empty="Nothing waiting on you." />}
    </>
  )
}
