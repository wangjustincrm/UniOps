import { ArrowRight, CircleCheck, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { START_ID } from './stepLayout'
import type { StepProblem } from './stepReview'
import type { SummaryLine } from './stepSummary'
import type { StepStart } from './stepWords'

/** "What this rule does", above the steps: a line for every branch, made from them. */
export function StepSummary({ start, lines }: { start: StepStart; lines: SummaryLine[] }) {
  return (
    <section aria-label="What this rule does" className="rounded-lg bg-neutral-100 px-4 py-3 text-sm text-neutral-800" data-step-summary>
      <h3 className="font-semibold text-neutral-900">What this rule does</h3>
      <p className="mt-1">{start.title}:</p>
      <ul className="mt-0.5 flex flex-col gap-0.5">
        {lines.map((l, i) => (
          <li key={i} className="flex gap-2 break-words" style={{ paddingLeft: `${l.level * 1.25}rem` }}>
            <span aria-hidden className="text-neutral-500">•</span><span className="min-w-0">{l.text}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** "Review steps", under them: what still has to be put right, each a link to its step; then the page's Save. */
export function ReviewSteps({ problems, nameOf, start, onShow, children }: {
  problems: StepProblem[]; nameOf: (id: string) => string; start: StepStart; onShow: (id: string) => void; children?: ReactNode
}) {
  return (
    <section aria-label="Review steps" className="flex flex-wrap items-end justify-between gap-3 rounded-lg border border-neutral-200 bg-white px-4 py-3 text-sm" data-step-review>
      <div className="min-w-0 flex-1 basis-72">
        <h3 className="font-semibold text-neutral-900">Review steps</h3>
        {problems.length === 0 ? (
          <p className="mt-1 flex items-center gap-1.5 text-neutral-700"><CircleCheck className="h-4 w-4 shrink-0 text-success-700" aria-hidden />Every step is complete.</p>
        ) : (
          <>
            <p className="mt-1 flex items-center gap-1.5 text-neutral-700">
              <TriangleAlert className="h-4 w-4 shrink-0 text-warning-700" aria-hidden />
              {problems.length === 1 ? 'One thing to put right' : `${problems.length} things to put right`} before it can be saved:
            </p>
            <ul className="mt-1 flex flex-col gap-1.5">
              {problems.map((p) => (
                <li key={`${p.id} ${p.text}`}>
                  <button type="button" onClick={() => onShow(p.id)}
                    className="group rounded text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600">
                    <span className="font-medium text-primary-700 underline-offset-2 group-hover:underline">{p.id === START_ID ? start.title : nameOf(p.id)}
                      <ArrowRight className="ml-0.5 inline h-3.5 w-3.5" aria-hidden /></span>
                    <span className="block text-neutral-700">{p.text}</span>
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      {children}
    </section>
  )
}
