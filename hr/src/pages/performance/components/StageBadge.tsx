import { Badge, type BadgeTone } from '@uniops/shell'
import type { ReviewRow, Stage } from '@/lib/performance'
import { STATUS_LABEL } from '@/lib/performance'

const STAGE: Record<Stage, { label: string; tone: BadgeTone }> = {
  waiting: { label: 'Not started', tone: 'outline' },
  assessment: { label: 'Assessment', tone: 'warning' },
  ready_to_share: { label: 'Ready to share', tone: 'blue' },
  acknowledgement: { label: 'Acknowledgement', tone: 'blue' },
  closed: { label: 'Closed', tone: 'success' },
  withdrawn: { label: 'Withdrawn', tone: 'neutral' },
}

export function StageBadge({ stage }: { stage: Stage }) {
  const s = STAGE[stage]
  return <Badge variant={s.tone}>{s.label}</Badge>
}

/** Where a review stands as a whole: its current stage while open. */
export function ReviewStatus({ row }: { row: Pick<ReviewRow, 'status' | 'stage'> }) {
  if (row.status === 'open' && row.stage) return <StageBadge stage={row.stage} />
  if (row.status === 'open') return <Badge variant="warning">Outcome to record</Badge>
  const tone: BadgeTone = row.status === 'closed' ? 'success' : row.status === 'awaiting_hr' ? 'warning' : 'neutral'
  return <Badge variant={tone}>{STATUS_LABEL[row.status] ?? row.status}</Badge>
}
