/** Print-and-check-in page (PRD §2.2 / §2.3 / VMS-LB-007).
 *
 * Flow when the user lands here from VisitDetailPage:
 *   1. Fetch visit + visitor + host.
 *   2. Render the badge (BadgePreview) full-page.
 *   3. POST /print-badge → atomic check-in on backend.
 *   4. On success, trigger window.print() so the browser print dialog opens.
 *   5. Provide a "Back to visit" button.
 *
 * Reprints reach here through `?reason=<text>` query param — passed straight
 * through to the API.
 */
import { useEffect, useRef, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { BackLink, useDocTabTitle } from '@/components/BackLink'
import { AlertCircle, ArrowLeft, Printer } from 'lucide-react'
import {
  useVisit, useVisitor, useUserBrief, usePrintBadge, useBadgeConfig, useAreaRules,
} from '@/services/api'
import { BadgePreview } from '@/components/BadgePreview'

import { Button, Spinner, docTabTitle } from '@uniops/shell'
/** Printed badge size as a fraction of the designed size (140mm wide).
 *  0.7 is what operators were setting by hand in the print dialog. */
const BADGE_PRINT_SCALE = 0.7

export default function BadgePrintPage() {
  const { visitId } = useParams<{ visitId: string }>()
  const [searchParams] = useSearchParams()
  const reprintReason = searchParams.get('reason') || null

  const { data: visit, isLoading: vLoading, error } = useVisit(visitId)
  const { data: visitor, isLoading: visitorLoading } = useVisitor(visit?.visitor_id)
  useDocTabTitle(docTabTitle('Visit', { loading: vLoading || visitorLoading, found: !!visitor, number: visitor && `${visitor.first_name} ${visitor.last_name}`, prefix: 'Badge ' }))
  const { data: host }                               = useUserBrief(visit?.host_id)
  const print                                        = usePrintBadge(visitId)
  const { data: badgeConfig } = useBadgeConfig()
  const { data: areaRules, isLoading: rulesLoading } = useAreaRules()

  // A visit that may not get a badge (VMS-CI-010, §6.2) — the same rules the
  // server's print-badge applies — shows neither the badge nor Print, even
  // when the page is opened by its URL (ISS-0420 A36). Only a visit that may
  // print keeps the manual Print button for a slow or stuck check-in call.
  const blockReason = (() => {
    if (!visit) return null
    if (visit.status === 'pending_approval') return 'This visit is pending approval. Its badge can be printed once it is approved.'
    if (visit.status === 'cancelled' || visit.status === 'checked_out' || visit.status === 'no_show') {
      const label = visit.status === 'checked_out' ? 'checked out' : visit.status === 'no_show' ? 'a no-show' : 'cancelled'
      return `This visit is ${label}, so no badge can be printed for it.`
    }
    // VMS-CI-005 (ISS-0449): the same ID check as the visit page and the
    // server — the URL alone must not print a badge for an unverified visitor.
    // (Still loading the visitor: no verdict yet — nothing prints without it.)
    if (!visitor) return null
    const people = [visitor, ...(visit.additional_visitors ?? [])]
    if (people.some((v) => !v?.id_verified)) {
      return 'Tick “ID Verified” for every visitor on the visit page before printing the badge.'
    }
    const rule = areaRules?.[visit.access_area]
    if (rule?.requires_health_declaration && visit.health_decl_status !== 'passed') {
      return 'Every visitor needs a passing health declaration before this badge can be printed.'
    }
    return null
  })()
  const mayPrint = !!visit && !rulesLoading && blockReason === null

  // Track whether we've already called print-badge for this page visit.
  // (Without this guard, React 19's StrictMode dev double-mount would
  //  trigger the API twice and create a spurious reprint row.)
  const printCalled = useRef(false)
  const [readyToPrint, setReadyToPrint] = useState(false)

  // Stable references for the mutation API so the trigger effect's deps don't
  // include the whole `print` object (which is a new reference every render
  // and was retriggering the effect after each mutation state change).
  const mutate = print.mutate

  // Phase 1: once visit + visitor + host are loaded → call the API.
  useEffect(() => {
    if (!visit || !visitor || !mayPrint || printCalled.current) return
    printCalled.current = true
    mutate(
      { template_used: 'standard', reprint_reason: reprintReason },
      { onSuccess: () => setReadyToPrint(true) },
    )
  }, [visit, visitor, mayPrint, reprintReason, mutate])

  // Phase 2: once the API write has succeeded → open the browser print dialog.
  useEffect(() => {
    if (!readyToPrint) return
    // Tiny defer so the DOM paints the badge layout before the dialog opens.
    const t = setTimeout(() => window.print(), 100)
    return () => clearTimeout(t)
  }, [readyToPrint])

  const loading = vLoading || (print.isPending && !print.error)
  const additionalVisitors = visit?.additional_visitors ?? []

  return (
    <div className="badge-print-root">
      {/* Toolbar (hidden in print output) */}
      <div className="no-print mb-4 flex items-center justify-between gap-3">
        <BackLink
          to={`/${visitId}`}
          className="inline-flex items-center gap-1.5 rounded-md border border-line-strong bg-surface px-3 py-1.5 text-sm text-fg-secondary hover:bg-surface-subtle"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to visit
        </BackLink>
        {/* Manual print is always available once the badge layout has rendered
            — even if the check-in API is slow or stuck, the operator can still
            print the badge. */}
        {visit && visitor && mayPrint && (
          <Button size="sm"
            onClick={() => window.print()}
           
          >
            <Printer className="h-4 w-4" />
            {readyToPrint ? 'Print again' : 'Print now'}
          </Button>
        )}
      </div>

      {/* Status banner (also hidden in print output) */}
      {print.error && (
        <div className="no-print mb-4 flex items-start gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-medium">Could not record this badge print.</p>
            <p className="text-xs">{print.error.message}</p>
          </div>
        </div>
      )}
      {loading && (
        <div className="no-print mb-4 flex items-center gap-2 rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-sm text-warning-fg">
          <Spinner className="text-current" />
          {vLoading ? 'Loading visit…' : 'Recording check-in…'}
        </div>
      )}
      {error && (
        <div className="no-print mb-4 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          {error.message}
        </div>
      )}
      {blockReason && (
        <div className="no-print mb-4 flex items-start gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <p>{blockReason}</p>
        </div>
      )}

      {/* Two identical copies per visitor, side-by-side in a row — cut the pair
          out and fold along the centre to cover both faces of the badge holder.
          Each visitor's pair gets its own page (see the @media print block). */}
      {visit && visitor && mayPrint && (
        <>
          {[visitor, ...additionalVisitors].map((v) => (
            <div key={v.id} className="badge-pair">
              <BadgePreview visit={visit} visitor={v} host={host ?? null} config={badgeConfig} />
              <BadgePreview visit={visit} visitor={v} host={host ?? null} config={badgeConfig} />
            </div>
          ))}
        </>
      )}

      {/* Print layout: landscape, two copies per row, one visitor pair per page.
          The badge is designed at 140mm; printed at that size it does not fit
          the badge holder, and operators had to set Scale = 70% in the print
          dialog by hand every time. The print CSS now applies that 70% itself
          (BADGE_PRINT_SCALE), so the dialog is left at its default 100%. */}
      <style>{`
        .badge-pair {
          display: flex;
          gap: 4mm;
          justify-content: center;
          align-items: flex-start;
          margin-bottom: 8mm;
        }
        .badge-pair > .badge-card { flex: 0 0 auto; }
        @media print {
          /* Same as "Scale 70%" in the print dialog: \`zoom\` shrinks the
             layout box (fonts, QR, mm sizes and page breaks alike), unlike
             transform: scale(), which would leave page breaks at full size.
             140mm × 0.7 ≈ 98mm per badge; the pair ≈ 199mm, well inside the
             259mm printable width of landscape Letter. */
          .badge-pair { zoom: ${BADGE_PRINT_SCALE}; }
          /* The tab shell renders each page inside fixed-height, absolutely
             positioned, scrolling boxes (AppLayout h-screen + TabHost
             "absolute inset-0 overflow-y-auto"). On paper that box is one
             screen tall, so a visit with several visitors printed only the
             first page. Put every ancestor of the badges back into normal
             flow for printing — scoped with :has() so nothing else changes. */
          *:has(.badge-pair) {
            position: static !important;
            inset: auto !important;
            height: auto !important;
            max-height: none !important;
            overflow: visible !important;
          }
          /* Landscape Letter via explicit swapped dimensions — the
             "letter landscape" keyword is ignored by some Chrome/Edge builds. */
          @page { size: 11in 8.5in; margin: 1cm; }
          body { background: white !important; }
          .no-print { display: none !important; }
          .badge-pair {
            margin-bottom: 0;
            page-break-after: always;
            page-break-inside: avoid;
            break-inside: avoid;
          }
          .badge-pair:last-child { page-break-after: auto; }
        }
      `}</style>
    </div>
  )
}
