/**
 * A rating, and how a record came to have it.
 *
 * ★ This was on the hazard register and nowhere else, which is the fault Kirk
 * reported as "saving the risk assessment does not update the form with the
 * results entered". An incident has an <span>Assess the risk</span> button; the
 * assessment saved correctly every time and the incident then showed nothing at
 * all — no rating, no band, no sign it had happened. Somebody scoring an
 * incident had no way to tell whether their work had been recorded, and the
 * specification asks for a completed matrix to be kept with the record as part
 * of its history. Both halves are this component, so anything that can be
 * assessed shows its assessments in the same shape.
 *
 * The words go beside the numbers. "2" says nothing on its own — the second
 * acceptance round asked it outright, "is 2 bad or good?" — and the matrix
 * scores severity differently depending on which consequence it was judged
 * against, so the number is not interpretable without saying which.
 */
import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { formatDateTime } from '@/lib/formatDate'
import { LoadFailedNote } from '@/components/ui'

/** The matrix's own order, not the alphabet's. */
const RATING_TONE: Record<string, string> = {
  critical: 'bg-danger-600 text-white',
  serious: 'bg-danger-50 text-danger-700',
  moderate: 'bg-warning-50 text-warning-700',
  acceptable: 'bg-success-50 text-success-700',
}

export interface Assessment {
  id: string; consequence_type: string
  likelihood_code: string; likelihood_label: string | null
  severity_level: number; severity_label: string | null
  rating: string; controls: string | null
  /** Round 12, HAZ-02: what the hazard register's old form called Controls. */
  controls_in_place?: string | null
  hazard_label: string | null
  residual_likelihood_code: string | null; residual_severity_level: number | null
  residual_rating: string | null
  /** ★ UAT 19: how likely as a number (the matrix's order, from 0). */
  likelihood_number?: number | null; residual_likelihood_number?: number | null
  assessed_by_name: string | null; assessed_at: string
  by_anonymous_reporter?: boolean
  hierarchy_controls?: { id: string; label: string }[]
  hazard_controls?: { id: string; label: string }[]
}

export function RatingBadge({ rating }: { rating: string | null }) {
  if (!rating) {
    return (
      <span className="rounded-full bg-neutral-100 px-2 py-0.5 text-[11px] font-semibold text-neutral-600">
        Not assessed
      </span>
    )
  }
  const tone = RATING_TONE[rating.toLowerCase()] ?? 'bg-neutral-100 text-neutral-600'
  return (
    <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold capitalize ${tone}`}>
      {rating}
    </span>
  )
}

/** The query key an assessment dialog invalidates after saving. */
export const scoringKey = (sourceId: string) => ['risk-assessments', sourceId]

export function useScorings(sourceType: string, sourceId: string) {
  return useQuery({
    queryKey: scoringKey(sourceId),
    queryFn: () => api.get<Assessment[]>(
      `/api/v1/risk/assessments?source_type=${sourceType}&source_id=${sourceId}`),
    // A route parameter that has not arrived yet would ask the server for the
    // assessments of nothing, which is a 422 drawn as a load failure.
    enabled: Boolean(sourceId),
  })
}

export function RiskScoringHistory({
  sourceType, sourceId, emptyNote, showHazard = false,
}: {
  sourceType: string
  sourceId: string
  /** What "none yet" should say in the reader's own terms. */
  emptyNote: string
  /** An incident is scored per hazard, so it says which; a hazard is itself the hazard. */
  showHazard?: boolean
}) {
  const scorings = useScorings(sourceType, sourceId)
  const frame = 'mt-3 border-t border-neutral-100 pt-3 text-xs'

  if (scorings.isLoading) {
    return <p className={`${frame} text-neutral-500`}>Loading…</p>
  }
  // ★ A failed read is not an absence. "Not scored yet" is a claim about the
  // record, and making it on the strength of a request that never answered is
  // how somebody scores the same incident twice.
  if (scorings.isError) {
    return (
      <div className={frame}>
        <LoadFailedNote what="The risk assessments" />
      </div>
    )
  }
  if (!scorings.data?.length) {
    return <p className={`${frame} text-neutral-500`}>{emptyNote}</p>
  }
  // ★ Round 8, question 5: on an incident, "can the results be laid out in
  // spreadsheet format with the following headings: Completed by, date & time,
  // Hazard, judged on, how likely, how bad, risk level, Hazard controls, how
  // likely, how bad, final assessment." ★ UAT 19 changed the look, not the
  // content: "make the incident risk assessment on all the other forms look
  // the same as the food safety risk assessment once it is completed. lay it
  // out with 'before controls' on top of 'how likely' and 'how bad' and 'after
  // controls' over the 'how likely' and 'how bad'. make sure the 'Judged on'
  // is also one of the columns on the left side of the assessment." So each
  // assessment is a card, as the food safety one is, its figures numbers in
  // grey boxes under their headings. One look for every record scored against
  // the matrix (UAT 15), the hazard's included.
  return (
    <ul className="mt-3 flex flex-col gap-2.5 border-t border-neutral-100 pt-3">
      {scorings.data.map((a) => (
        <li key={a.id}><AssessmentCard a={a} showHazard={showHazard} /></li>
      ))}
    </ul>
  )
}


interface MatrixLabels {
  consequences?: { code: string; label: string; severity?: Record<string, string> }[]
  likelihood?: { code: string; label: string; number?: number }[]
}

export function useMatrixLabels() {
  return useQuery({
    queryKey: ['risk-matrix'],
    queryFn: () => api.get<MatrixLabels>('/api/v1/risk/matrix'),
  })
}

/** ★ UAT 19: how likely as a number — 0 Virtually impossible, 1 Only slightly
 *  possible, and so on. The server's number; the letter only if it has none. */
export function likelihoodNumber(code: string | null, number: number | null | undefined,
                                 matrix?: MatrixLabels): string {
  if (!code) return '—'
  const n = number ?? matrix?.likelihood?.find((l) => l.code === code)?.number
  return n === undefined || n === null ? code : String(n)
}

const FIGURE_BOX = 'rounded-md bg-neutral-50 px-1.5 py-1.5 text-center align-top'

/** A number in a grey box with its words under it — the food safety card's figure. */
function Figure({ value, words }: { value: string | number; words?: string | null }) {
  return (
    <td className={FIGURE_BOX}>
      <span className="block text-lg font-semibold tabular-nums text-neutral-900">{value}</span>
      {words && <span className="block text-[11px] leading-snug text-neutral-600">{words}</span>}
    </td>
  )
}

function AssessmentCard({ a, showHazard }: { a: Assessment; showHazard: boolean }) {
  const matrix = useMatrixLabels()
  const consequence = matrix.data?.consequences?.find((c) => c.code === a.consequence_type)
  const judgedOn = consequence?.label
    ?? a.consequence_type.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())
  // ★ UAT 20 leftover: "After controls — How bad" showed the number alone.
  // Its wording is not kept on the assessment either; the matrix's own words
  // for that level, on the consequence it was judged on, as Before shows.
  const residualSeverityLabel = a.residual_severity_level === null
    ? null : consequence?.severity?.[String(a.residual_severity_level)] ?? null
  // The residual likelihood's wording is not kept on the assessment; the
  // matrix's own is shown for it.
  const residualLabel = matrix.data?.likelihood?.find((l) => l.code === a.residual_likelihood_code)?.label
  const controls = [...(a.hierarchy_controls ?? []), ...(a.hazard_controls ?? [])]
  const final = a.residual_rating
  const group = 'px-1 pb-0.5 text-center text-[11px] font-semibold uppercase tracking-wide text-neutral-700'
  const head = 'px-1 text-center text-[11px] font-normal uppercase tracking-wide text-neutral-500'
  const box = FIGURE_BOX
  return (
    <div className="rounded-lg border border-neutral-200 bg-white p-3">
      {showHazard && a.hazard_label && (
        <p className="mb-1.5 text-sm font-semibold text-neutral-900">{a.hazard_label}</p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] border-separate border-spacing-1 text-xs">
          <thead>
            <tr>
              <th rowSpan={2} className={`${head} w-[18%] text-left align-bottom`}>Judged on</th>
              <th colSpan={3} className={`${group} border-b border-neutral-200`}>Before controls</th>
              <th colSpan={3} className={`${group} border-b border-neutral-200`}>After controls</th>
            </tr>
            <tr>
              <th className={head}>How likely</th>
              <th className={head}>How bad</th>
              <th className={head}>Risk level</th>
              <th className={head}>How likely</th>
              <th className={head}>How bad</th>
              <th className={head}>Final assessment</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              {/* Round 12, HAZ-08: Judged on in bold. */}
              <td className="rounded-md bg-neutral-50 px-2 py-1.5 align-middle text-sm font-semibold text-neutral-900">
                {judgedOn}
              </td>
              <Figure value={likelihoodNumber(a.likelihood_code, a.likelihood_number, matrix.data)}
                      words={a.likelihood_label} />
              <Figure value={a.severity_level} words={a.severity_label} />
              <td className={`${box} align-middle`}><RatingBadge rating={a.rating} /></td>
              <Figure value={likelihoodNumber(a.residual_likelihood_code, a.residual_likelihood_number, matrix.data)}
                      words={residualLabel} />
              <Figure value={a.residual_severity_level ?? '—'} words={residualSeverityLabel} />
              <td className={`${box} align-middle`}>
                {final ? (
                  <>
                    <RatingBadge rating={final} />
                    <span className={`mt-1 block text-[11px] font-medium ${final === 'acceptable' ? 'text-success-700' : 'text-danger-700'}`}>
                      {final === 'acceptable' ? 'Acceptable' : 'Still too high'}
                    </span>
                  </>
                ) : <span className="text-neutral-500">Not reassessed</span>}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      {controls.length > 0 && (
        <p className="mt-2 text-sm text-neutral-700">
          <span className="font-medium text-neutral-800">Hazard controls:</span> {controls.map((c) => c.label).join('; ')}
        </p>
      )}
      {a.controls_in_place && (
        <p className="mt-1 text-sm text-neutral-700">Controls in place: {a.controls_in_place}</p>
      )}
      {a.controls && <p className="mt-1 text-sm text-neutral-700">Remaining: {a.controls}</p>}
      <p className="mt-1 text-xs text-neutral-500">
        {a.by_anonymous_reporter ? 'The reporter (anonymous)' : a.assessed_by_name ?? 'Someone'} · {formatDateTime(a.assessed_at)}
      </p>
    </div>
  )
}
