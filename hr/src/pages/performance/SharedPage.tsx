import { Alert, LoadingState, PageHeader } from '@uniops/shell'
import { useShared } from '@/lib/performance'
import { ReviewTable } from './components/ReviewTable'

/** PR-ROL-03: closed results HR has given me read access to. */
export default function SharedPage() {
  const { data, isLoading, error } = useShared()
  return (
    <>
      <PageHeader title="Shared with me" description="Closed review results HR has given you read access to. Each time you open one, it is recorded." />
      {error && <Alert tone="danger">{(error as Error).message}</Alert>}
      {isLoading ? <LoadingState /> : <ReviewTable rows={data?.items} empty="Nothing has been shared with you." />}
    </>
  )
}
