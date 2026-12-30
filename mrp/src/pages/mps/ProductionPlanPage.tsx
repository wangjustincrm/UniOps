// Production Plan / MPS — design §6.6 page 3, Phase 1B Task 6. The most
// valuable screen of the feature: generate a Master Production Schedule off
// a confirmed forecast version, see per-month capacity occupancy, review/
// adjust individual plan lines, and Confirm & Release into mrp_demands
// (Phase 1C's material requirements calc consumes that table next).
//
// Backend is mrp-api's /mps/* (app/api/v1/mps.py, Task 4) — see mpsApi.ts's
// header for the endpoint contracts and permission keys. Not wired into
// nav/routes here — that's Task 7.
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Sparkles, AlertTriangle, Download, PackageCheck } from 'lucide-react'
import { PageTitle, Button, ConfirmDialog, FormField, Input, Select, MenuItem, Modal, Badge, Card, LoadingState, errorText, ActionMessages, useActionMessages, runAction } from '@uniops/shell'
import { isApiError } from '@/lib/api'
import { StatusBadge } from '@/components/StatusBadge'
import { RunPicker, SetActiveButton } from './RunPicker'
import { usePermissions } from '@/hooks/usePermissions'
import { materialsApi, type MaterialOption } from '@/lib/materials'
import { forecastApi, saveBlob } from '@/pages/forecast/forecastApi'
import { bomStatusApi } from '@/pages/forecast/bomStatusApi'
import { capacityApi, findExistingException } from '@/pages/capacity/capacityApi'
import { closesWeek, findSkuClosure } from '@/pages/capacity/closedWeek'
import { mpsApi, type MpsLine, type WeekGridEntry } from './mpsApi'
import { ProductionMatrix, DEMAND_ROW_NOTE } from './ProductionMatrix'
import { PlanningRulesPanel } from './PlanningRulesPanel'
import { AdjustDrawer } from './AdjustDrawer'
import { WeekDrawer } from './WeekDrawer'

function formatQty(n: number): string {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 }).format(n)
}

const EMPTY_STRING_SET: ReadonlySet<string> = new Set()

// Display-only unit toggle for the matrix — the stored/planning unit is
// always kg (capacity/MPS math depends on it); this only scales what's
// shown. Same convention as SalesForecastPage's DisplayUnit/localStorage
// pair, distinct storage key per page.
type DisplayUnit = 'kg' | 't'
const DISPLAY_UNIT_STORAGE_KEY = 'mrp.plan.displayUnit'

function loadDisplayUnit(): DisplayUnit {
  try {
    const v = window.localStorage.getItem(DISPLAY_UNIT_STORAGE_KEY)
    return v === 'kg' || v === 't' ? v : 't'
  } catch {
    return 't' // localStorage unavailable (e.g. privacy mode) — fall back to the default
  }
}

/** A single ProductionMatrix Planned cell can aggregate more than one
 *  MpsLine (e.g. two different demand_months pre-built into the same
 *  plan week, or several weeks rolled into one collapsed month's summary
 *  column) — see ProductionMatrix.tsx's `onAdjustCell` contract and Task
 *  4's report. This picker lets the planner disambiguate which of the
 *  underlying lines they meant to adjust before the single-line
 *  AdjustDrawer opens. */
function AdjustCellPicker({
  lines, materialsByCode, formatValue, onPick, onClose,
}: {
  lines: MpsLine[]
  materialsByCode: Map<string, MaterialOption>
  formatValue: (kg: number) => string
  onPick: (line: MpsLine) => void
  onClose: () => void
}) {
  const code = lines[0]?.material_code ?? ''
  const name = materialsByCode.get(code)?.name

  return (
    <Modal
      open
      onClose={onClose}
      title="Select a line"
      description={<span className="font-mono text-xs">{code}{name && name !== code ? ` · ${name}` : ''}</span>}
      size="full"
      className="max-w-sm"
      bodyClassName="p-0"
    >
        <div className="max-h-80 overflow-y-auto px-2 py-2">
          {lines.map((line) => (
            <MenuItem
              key={line.id}
              type="button"
              onClick={() => onPick(line)}
              className="justify-between"
            >
              <span className="text-fg-secondary">demand {line.demand_month}</span>
              <span className="font-mono text-fg">{formatValue(Number(line.qty))}</span>
            </MenuItem>
          ))}
        </div>
    </Modal>
  )
}

export default function ProductionPlanPage() {
  const queryClient = useQueryClient()
  const msgs = useActionMessages()
  const permsQuery = usePermissions()
  const canExecute = !!permsQuery.data?.permissions['mrp.run.execute']
  const canRelease = !!permsQuery.data?.permissions['mrp.proposal.confirm']
  const canView = !!permsQuery.data?.permissions['mrp.report.view']
  // Gates WeekDrawer's checkbox (same key capacity/*.tsx uses for rule/
  // exception writes) — deliberately independent of canExecute/canRelease:
  // marking a maintenance week is a capacity-parameter change, not a
  // run-execution or release action.
  const canWriteParams = !!permsQuery.data?.permissions['mrp.param.write']

  // ── Display unit (kg/tonne) ─────────────────────────────────────────────
  const [displayUnit, setDisplayUnit] = useState<DisplayUnit>(() => loadDisplayUnit())
  useEffect(() => {
    try {
      window.localStorage.setItem(DISPLAY_UNIT_STORAGE_KEY, displayUnit)
    } catch {
      // localStorage unavailable — display-only preference, safe to drop
    }
  }, [displayUnit])
  function formatValue(kg: number): string {
    const n = displayUnit === 't' ? kg / 1000 : kg
    return new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 }).format(n)
  }

  // ── Confirmed forecast versions (Generate can only run off one — mps.py's
  // create_run() 409s otherwise, so the picker only ever offers confirmed
  // ones rather than showing a choice that would just fail). ──────────────
  const versionsQuery = useQuery({
    queryKey: ['forecast-versions'],
    queryFn: () => forecastApi.listVersions(1, 100),
  })
  const confirmedVersions = useMemo(
    () => (versionsQuery.data?.items ?? []).filter((v) => v.status === 'confirmed'),
    [versionsQuery.data],
  )
  const [manualVersionId, setManualVersionId] = useState<string | null>(null)
  const selectedVersionId = manualVersionId ?? confirmedVersions[0]?.id ?? null

  // The single most-recently-confirmed outlook among the (now possibly
  // several) coexisting confirmed ForecastVersions — Continuous Sales
  // Forecast Task 4 dropped the old supersede-on-confirm rule, so more than
  // one can be 'confirmed' at once. Ties (identical confirmed_at) resolve
  // to whichever is encountered last; versions with a null confirmed_at
  // (shouldn't happen for status='confirmed', but be defensive) never win.
  const latestConfirmedVersion = useMemo(() => {
    let latest: (typeof confirmedVersions)[number] | null = null
    for (const v of confirmedVersions) {
      if (!v.confirmed_at) continue
      if (!latest?.confirmed_at || new Date(v.confirmed_at) >= new Date(latest.confirmed_at)) {
        latest = v
      }
    }
    return latest
  }, [confirmedVersions])

  // ── The active run ───────────────────────────────────────────────────────
  //
  // Which plan is on screen lives in the URL (`?run=<id>`), not in component
  // state. Held in state it was lost on every refresh — including the plan
  // that had just been released — and there was no way to link anyone to a
  // specific version.
  const [searchParams, setSearchParams] = useSearchParams()
  const runId = searchParams.get('run')

  function selectRun(id: string) {
    setSearchParams((params) => {
      const next = new URLSearchParams(params)
      next.set('run', id)
      return next
    }, { replace: true })
  }

  const runsQuery = useQuery({
    queryKey: ['mps-runs'],
    queryFn: () => mpsApi.list(),
  })
  const runs = useMemo(() => runsQuery.data ?? [], [runsQuery.data])
  const activeRun = useMemo(() => runs.find((r) => r.is_default) ?? null, [runs])
  const selectedSummary = useMemo(
    () => runs.find((r) => r.id === runId) ?? null, [runs, runId])

  // No `?run=` yet: open the plan in force, else the newest run there is.
  // An empty state is only correct when there are genuinely no runs.
  useEffect(() => {
    if (runId || runs.length === 0) return
    selectRun((activeRun ?? runs[0]).id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, runs, activeRun])

  const runQuery = useQuery({
    queryKey: ['mps-run', runId],
    queryFn: () => mpsApi.get(runId as string),
    enabled: !!runId,
  })
  const run = runQuery.data ?? null
  const isReleased = run?.status === 'released' || run?.status === 'superseded'
  // A superseded plan belongs to a horizon group a newer one has taken
  // over. It stays readable forever, but nothing about it can change.
  const isHistorical = run?.status === 'superseded'

  // Which confirmed outlook this run was generated from (Task 10, design
  // §8 "one active released plan"): confirmedVersions is the same list the
  // "Forecast Version" picker above draws from, so a run's
  // forecast_version_id should always resolve here — but if it doesn't
  // (e.g. list still loading, or some future path confirms off a
  // non-confirmed version) fall back to null and treat that as non-latest
  // rather than silently skipping the warning.
  const runVersion = useMemo(
    () => confirmedVersions.find((v) => v.id === run?.forecast_version_id) ?? null,
    [confirmedVersions, run],
  )
  const isLatestOutlook = !!run && !!latestConfirmedVersion && run.forecast_version_id === latestConfirmedVersion.id

  function invalidateRun() {
    return queryClient.invalidateQueries({ queryKey: ['mps-run', runId] })
  }

  /** Refresh the open run AND the version list.
   *
   *  Anything that creates a run or changes its status must call this, not
   *  `invalidateRun` alone: the list is what the version picker renders, and
   *  leaving it stale showed a planner who had just generated two plans an
   *  empty picker saying "Select a plan" — the runs existed, the API
   *  returned them, and the page was still holding the answer it got at
   *  mount. A release also flips other runs to superseded, so the list is
   *  wrong after that too, not just longer. */
  function invalidateRunAndList() {
    return Promise.all([
      queryClient.invalidateQueries({ queryKey: ['mps-run', runId] }),
      queryClient.invalidateQueries({ queryKey: ['mps-runs'] }),
      // The comparison names "the plan in force": after Set as active or a
      // release it must be read again, or it still names the old one
      // (ISS-0452 C).
      queryClient.invalidateQueries({ queryKey: ['mps-diff'] }),
    ])
  }

  // ── Comparison ────────────────────────────────────────────────────────
  // Off by default: most of the time a planner opens this page to read the
  // plan, not to audit it. When on, the server picks the previous version
  // of this run's own group unless one is named explicitly.
  const [comparing, setComparing] = useState(false)
  const diffQuery = useQuery({
    queryKey: ['mps-diff', runId],
    queryFn: () => mpsApi.diff(runId as string),
    enabled: comparing && !!runId,
  })
  const diff = diffQuery.data ?? null

  const diffByCell = useMemo(() => {
    if (!comparing || !diff) return undefined
    const map = new Map<string, { before: number; after: number; delta: number }>()
    for (const cell of diff.cells) {
      map.set(`${cell.material_code}::${cell.plan_week_start}`, {
        before: Number(cell.before), after: Number(cell.after), delta: Number(cell.delta),
      })
    }
    return map
  }, [comparing, diff])

  const [activating, setActivating] = useState(false)
  const [confirmActivate, setConfirmActivate] = useState(false)

  async function handleSetActive() {
    if (!runId) return
    // A refusal throws: the dialog shows it and stays open.
    setActivating(true)
    try {
      // runAction: the other open tabs (Purchase Suggestions …) re-read too.
      await runAction(() => mpsApi.setDefault(runId))
      await invalidateRunAndList()
      msgs.success('This plan is now the one purchasing works from.')
      setConfirmActivate(false)
    } finally {
      setActivating(false)
    }
  }

  // Materials master, for the table's Product column (name is not part of
  // MpsLineResponse — see mpsApi.ts). Same fetch-whole-master-once pattern
  // as ForecastPage.tsx/BomExplorerPage.tsx (materialsApi.listAll() pages
  // through mdm-api's ~2600-row master once, cached 5 minutes).
  const materialsAllQuery = useQuery({
    queryKey: ['mps-materials-all'],
    queryFn: () => materialsApi.listAll(),
    enabled: !!runId,
    staleTime: 5 * 60_000,
  })
  const materialsByCode = useMemo(() => {
    const map = new Map<string, MaterialOption>()
    for (const m of materialsAllQuery.data ?? []) map.set(m.code, m)
    return map
  }, [materialsAllQuery.data])

  // No-BOM flagging (Continuous Sales Forecast Task 9, spec §8b): 1B never
  // explodes BOMs, so this is display-only — but a planner reviewing a run
  // should still see which lines have no established formulation yet.
  // Same batch source (mdm-api's /boms/exist) the Sales Forecast grid uses —
  // see bomStatusApi.ts — so "has a BOM" is defined in exactly one place.
  const runProductCodes = useMemo(
    () => [...new Set((run?.lines ?? []).map((l) => l.material_code))].sort(),
    [run],
  )
  const bomStatusQuery = useQuery({
    queryKey: ['mps-bom-status', runProductCodes],
    queryFn: () => bomStatusApi.withBom(runProductCodes),
    enabled: runProductCodes.length > 0,
    staleTime: 5 * 60_000,
  })
  const noBomCodes = useMemo(() => {
    const withBom = bomStatusQuery.data
    if (!withBom) return EMPTY_STRING_SET
    const s = new Set<string>()
    for (const code of runProductCodes) if (!withBom.has(code)) s.add(code)
    return s
  }, [runProductCodes, bomStatusQuery.data])

  // Capacity exceptions — double duty since round 1's review fix:
  //  (1) WeekDrawer's source for "does this week already have a maintenance
  //      exception, and is it active" (its own read-before-write upsert
  //      rule, see capacityApi.ts's `findExistingException` doc: at most
  //      one exception row can ever exist per week+scope+constraint, so
  //      re-marking a week must PATCH that row, never POST a second one).
  //  (2) ProductionMatrix's grey-tint/wrench signal. Round 1: this used to
  //      read `run.capacity_occupancy` instead — WRONG, because occupancy
  //      is built from the run's own LINES (mrp-api's
  //      `_compute_capacity_occupancy`) and a maintenance week has ZERO
  //      lines by construction (`_week_can_host` closes it to all
  //      placement) — so the tint vanished the instant a planner did the
  //      one thing the WeekDrawer save message tells them to do
  //      (Recalculate), and stayed gone on reload. Exceptions describe what
  //      is CONFIGURED, not what got PLACED, so they don't share that blind
  //      spot. (The alternative — have the backend emit an occupancy row
  //      for every week_grid entry regardless of lines — would work too,
  //      but reshapes a response several other things already read
  //      ["how full is this week"] for a display concern this file alone
  //      has; reusing the query already on this page is the smaller,
  //      better-scoped fix.)
  const exceptionsQuery = useQuery({
    queryKey: ['capacity-exceptions'],
    queryFn: () => capacityApi.listExceptions(),
    enabled: !!runId,
  })

  function invalidateExceptions() {
    return queryClient.invalidateQueries({ queryKey: ['capacity-exceptions'] })
  }

  // A CLOSED week — one the engine will not place anything into — is
  // tinted. The predicate is `capacityApi.closesWeek`, restated from
  // `mps_engine.py::_week_can_host`, so the tint means exactly what the
  // engine does: `max_output_qty <= 0` OR `max_sku_count < 1`, factory
  // scope, active.
  //
  // This used to test only `max_output_qty === 0`. `Max SKUs / week` is
  // offered in the Week Exceptions dropdown and its value field accepts 0,
  // so a week closed that way was fully honoured by the engine, never
  // tinted here, and then offered to the planner by WeekDrawer as an
  // unmarked week it could "mark as maintenance" — a second exception row
  // for the same week (different constraint_type, so the partial unique
  // index allows it) saying the same thing twice.
  //
  // A non-zero active max_output_qty override (a legitimate de-rate, not a
  // shutdown) is still deliberately NOT tinted — the week can host
  // production, just less of it. See WeekDrawer.tsx's round-1 finding #2.
  const maintenanceWeekStarts = useMemo(() => {
    const s = new Set<string>()
    for (const e of exceptionsQuery.data ?? []) {
      if (closesWeek(e)) s.add(e.week_start)
    }
    return s
  }, [exceptionsQuery.data])

  // ── Generate / Recalculate ──────────────────────────────────────────────
  const [generating, setGenerating] = useState(false)
  const [recalculating, setRecalculating] = useState(false)
  // Production Lead Time (mrp08, now WEEKS since the weekly rework): how
  // many weeks earlier than a demand month's last week the engine should
  // try to schedule production — default 4 matches the backend's own
  // default (mps.py's DEFAULT_PRODUCTION_LEAD_WEEKS) when omitted.
  const [leadWeeks, setLeadWeeks] = useState(4)

  async function handleGenerate() {
    if (!selectedVersionId) return
    setGenerating(true)
    try {
      const result = await runAction(() => mpsApi.generate(selectedVersionId, { production_lead_weeks: leadWeeks }))
      selectRun(result.id)
      await queryClient.invalidateQueries({ queryKey: ['mps-runs'] })
      msgs.success(`Generated ${result.run_no} — ${result.lines.length} line(s).`)
    } catch (err) {
      msgs.error(errorText(err, 'Could not generate the MPS run — please retry.', isApiError))
    } finally {
      setGenerating(false)
    }
  }

  async function handleRecalculate() {
    if (!runId) return
    setRecalculating(true)
    try {
      const result = await runAction(() => mpsApi.recalculate(runId))
      msgs.success(`Recalculated ${result.run_no} — ${result.lines.length} line(s).`)
      await invalidateRunAndList()
    } catch (err) {
      msgs.error(errorText(err, 'Could not recalculate this run — please retry.', isApiError))
    } finally {
      setRecalculating(false)
    }
  }

  // ── Adjust one line (from a matrix Planned cell) ────────────────────────
  // A cell can aggregate more than one MpsLine (ProductionMatrix.tsx's
  // onAdjustCell contract) — a single-line cell goes straight to the
  // drawer; a multi-line cell opens AdjustCellPicker first so the planner
  // disambiguates. Locking a line is now done from inside AdjustDrawer
  // itself (a `locked_by_planner` checkbox) rather than a bulk table
  // selection — MpsLineTable's row-checkbox Lock/Unlock action bar is
  // retired along with the table.
  const [adjustTarget, setAdjustTarget] = useState<MpsLine | null>(null)
  const [pickerLines, setPickerLines] = useState<MpsLine[] | null>(null)

  function handleAdjustCell(lines: MpsLine[]) {
    if (lines.length === 0) return
    if (lines.length === 1) {
      setAdjustTarget(lines[0])
      return
    }
    setPickerLines(lines)
  }

  // ── Mark a week (from a matrix week header) ─────────────────────────────
  // design §5.1's last bullet — same click-to-open interaction as
  // handleAdjustCell above, just keyed off a week column instead of a
  // Planned cell. See WeekDrawer.tsx's header comment for why this never
  // calls handleRecalculate directly: it's only ever offered via the
  // success message's action button, so a hand adjustment elsewhere in this
  // run doesn't get silently swept away by a recalculate the planner didn't
  // ask for.
  const [weekDrawerTarget, setWeekDrawerTarget] = useState<WeekGridEntry | null>(null)

  // ── Export ───────────────────────────────────────────────────────────────
  const [exporting, setExporting] = useState(false)

  async function handleExport() {
    if (!runId) return
    setExporting(true)
    try {
      const blob = await mpsApi.exportRun(runId, displayUnit)
      saveBlob(blob, null, 'production-plan.xlsx')
      msgs.success('Production plan exported.')
    } catch (err) {
      msgs.error(errorText(err, 'Could not export this run — please retry.', isApiError))
    } finally {
      setExporting(false)
    }
  }

  // ── Confirm & Release ────────────────────────────────────────────────────
  const [releaseConfirmOpen, setReleaseConfirmOpen] = useState(false)
  const [releasing, setReleasing] = useState(false)

  // Intent-product rows (planned SKUs with no ERP material code yet) this
  // run's generate/recalculate skipped entirely — see mpsApi.ts's
  // MpsSkippedIntent. mrp-api builds `stats.skipped_intent` as one entry
  // PER mrp_forecast_lines row (unique on version_id + material_code +
  // month, see mps.py's _skipped_intent_stats) — i.e. one intent PRODUCT
  // with 18 forecast months produces 18 entries, all with the same code
  // and name. Aggregated here by `code` (summing qty, keeping any one
  // name) so the count/list below describe products, not product-months —
  // the raw per-line array would report "18 intent products" for one and
  // repeat its name 18 times with no indication that's what happened.
  const skippedIntent = useMemo(() => {
    const raw = run?.stats?.skipped_intent ?? []
    const byCode = new Map<string, { code: string; name: string; namedFromLine: boolean; qty: number }>()
    for (const item of raw) {
      const qty = Number(item.qty)
      const existing = byCode.get(item.code)
      // `item.name` is nullable on the wire (mpsApi.ts's MpsSkippedIntent —
      // it is ForecastLine.intent_name, a nullable column, carried inside an
      // unvalidated JSONB `stats` blob). Falling back to the placeholder
      // code keeps the callout identifying SOMETHING; a bare null would have
      // rendered as "Not scheduled (intent):  · 700 kg". Also prefers a
      // non-null name from any later line of the same product over an
      // earlier null one.
      if (existing) {
        existing.qty += qty
        if (!existing.namedFromLine && item.name) {
          existing.name = item.name
          existing.namedFromLine = true
        }
      } else {
        byCode.set(item.code, {
          code: item.code,
          name: item.name ?? item.code,
          namedFromLine: !!item.name,
          qty,
        })
      }
    }
    return [...byCode.values()]
  }, [run])

  // FR-MPS-10: products this run planned with no shelf life on record. The
  // engine never builds them ahead, which otherwise looks like capacity
  // pressure. Deduplicated by code; a missing name falls back to the code.
  const noShelfLife = useMemo(() => {
    const byCode = new Map<string, string>()
    for (const item of run?.stats?.no_shelf_life ?? []) {
      if (!byCode.has(item.code) || (!byCode.get(item.code) && item.name)) byCode.set(item.code, item.name ?? '')
    }
    return [...byCode.entries()].map(([code, name]) => (name ? `${name} (${code})` : code))
  }, [run])

  const releaseSummary = useMemo(() => {
    if (!run) return null
    const releasable = run.lines.filter((l) => !l.capacity_gap)
    const productCount = new Set(releasable.map((l) => l.material_code)).size
    const totalQty = releasable.reduce((sum, l) => sum + Number(l.qty), 0)
    const prebuildCount = run.stats?.prebuild_count ?? run.lines.filter((l) => l.is_prebuild).length
    const gapCount = run.stats?.capacity_gap_count ?? run.lines.filter((l) => l.capacity_gap).length
    return { productCount, totalQty, prebuildCount, gapCount }
  }, [run])

  async function handleConfirmRelease() {
    if (!runId) return
    // A refusal throws: the dialog shows it and stays open.
    setReleasing(true)
    try {
      const result = await runAction(() => mpsApi.confirmRelease(runId))
      msgs.success(`Released ${result.run_no} — demand written to the MRP requirements table.`)
      setReleaseConfirmOpen(false)
      await invalidateRunAndList()
    } finally {
      setReleasing(false)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <PageTitle>Production Plan</PageTitle>
        {run && (
          <div className="flex items-center gap-2 text-sm text-fg-secondary">
            <span className="font-mono text-xs text-fg-muted">{run.run_no}</span>
            <StatusBadge status={run.status} />
            {runVersion && (
              <span className="text-xs text-fg-muted">
                from {runVersion.version_no} · anchor {runVersion.source_anchor_month ?? '—'}
              </span>
            )}
          </div>
        )}
      </div>

      {/* ── Toolbar: version picker + unit toggle + Generate/Recalculate/Export/Release ── */}
      <Card inset className="flex flex-wrap items-end justify-between gap-3 p-3">
        <div className="flex flex-wrap items-end gap-3">
          <FormField
            label="Forecast Version"
            htmlFor="mps-version"
            hint={confirmedVersions.length === 0 ? 'No confirmed forecast version available — confirm one first.' : undefined}
          >
            <Select
              id="mps-version"
              value={selectedVersionId ?? ''}
              onChange={(e) => setManualVersionId(e.target.value || null)}
              disabled={confirmedVersions.length === 0 || generating}
              className="flex min-w-[220px]"
            >
              {confirmedVersions.length === 0 && <option value="">No confirmed versions</option>}
              {confirmedVersions.map((v) => (
                <option key={v.id} value={v.id}>{v.version_no} · {v.horizon_start_month} · {v.horizon_months}mo</option>
              ))}
            </Select>
          </FormField>

          <div className="flex items-center gap-2">
            <span className="text-2xs font-medium text-fg-muted">Version</span>
            <RunPicker
              runs={runs}
              selectedId={runId}
              onSelect={selectRun}
              disabled={runsQuery.isLoading}
            />
            {/* An empty picker and a failed request look identical — which is
                how a stale list read as "no plans exist". Say which it is. */}
            {runsQuery.isError && (
              <span role="alert" className="text-xs text-danger-fg">
                Could not load the version list — retry or reload.
              </span>
            )}
            <Button
              type="button"
              size="sm"
              variant={comparing ? 'primary' : 'secondary'}
              aria-pressed={comparing}
              disabled={!runId}
              title="Show what changed against the previous version of this plan"
              onClick={() => setComparing((v) => !v)}
            >
              Compare
            </Button>
            {/* Switching the plan in force is an approval, not a plan run
                (ISS-0396, FR-ACC-02): the key the server checks. */}
            {canRelease && (
              <SetActiveButton
                run={selectedSummary}
                activeGroup={activeRun?.horizon_start_month ?? null}
                onActivate={() => setConfirmActivate(true)}
                pending={activating}
              />
            )}
          </div>

          <div className="flex items-center gap-2">
            <span className="text-2xs font-medium text-fg-muted">Unit</span>
            <div role="group" aria-label="Display unit" className="inline-flex overflow-hidden rounded-lg border border-line">
              <Button
                type="button"
                size="sm"
                variant={displayUnit === 'kg' ? 'primary' : 'secondary'}
                aria-pressed={displayUnit === 'kg'}
                onClick={() => setDisplayUnit('kg')}
                className="rounded-none border-0"
              >
                KG
              </Button>
              <Button
                type="button"
                size="sm"
                variant={displayUnit === 't' ? 'primary' : 'secondary'}
                aria-pressed={displayUnit === 't'}
                onClick={() => setDisplayUnit('t')}
                className="rounded-none border-0 border-l border-line"
              >
                Tonne
              </Button>
            </div>
          </div>
        </div>

        {/* items-end: the buttons stand on the line of the field, not of its label (ISS-0408) */}
        <div className="flex flex-wrap items-end gap-2">
          {canExecute && (
            <>
              <FormField label="Lead (weeks)" htmlFor="mps-lead-weeks">
                <Input
                  id="mps-lead-weeks"
                  type="number"
                  min={0}
                  max={52}
                  value={leadWeeks}
                  onChange={(e) => {
                    const n = Number(e.target.value)
                    setLeadWeeks(Number.isFinite(n) ? Math.min(52, Math.max(0, Math.trunc(n))) : 0)
                  }}
                  disabled={generating}
                  title="Applies when you Generate a new run; Recalculate keeps the run's lead."
                  className="flex w-20"
                />
              </FormField>
              <Button
                type="button" size="sm"
                onClick={handleGenerate}
                disabled={!selectedVersionId || generating}
                loading={generating}
                icon={<Sparkles className="h-3.5 w-3.5" />}
              >
                Generate
              </Button>
              <Button
                type="button" variant="secondary" size="sm"
                onClick={handleRecalculate}
                disabled={!run || isReleased || recalculating}
                loading={recalculating}
                icon={<RefreshCw className="h-3.5 w-3.5" />}
              >
                Recalculate
              </Button>
            </>
          )}
          {run && canView && (
            <Button
              type="button" variant="secondary" size="sm"
              onClick={handleExport}
              disabled={exporting}
              loading={exporting}
              icon={<Download className="h-3.5 w-3.5" />}
            >
              Export
            </Button>
          )}
          {run && !isReleased && canRelease && (
            <Button
              type="button" size="sm"
              onClick={() => setReleaseConfirmOpen(true)}
              disabled={recalculating || releasing}
            >
              <PackageCheck className="h-3.5 w-3.5" />
              Confirm &amp; Release
            </Button>
          )}
        </div>
      </Card>

      <ActionMessages {...msgs.props} />

      {isReleased && (
        <p role="status" className="rounded-md border border-line bg-surface-subtle px-3 py-2 text-sm text-fg-secondary">
          This run is released and immutable — lines can no longer be locked, adjusted, or recalculated.
        </p>
      )}

      {!runId && (
        <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-line-strong py-16 text-center">
          <p className="text-sm text-fg-muted">Pick a confirmed forecast version and Generate to produce a schedule.</p>
        </div>
      )}

      {runQuery.isError && (
        <p role="alert" className="rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          {errorText(runQuery.error, 'Could not load this MPS run.', isApiError)}
        </p>
      )}

      {runId && runQuery.isLoading && (
        <LoadingState label="Loading run…" className="py-12" />
      )}

      {/* A generated run with zero lines is not an error and not a capacity-rule
          problem: it means every forecast month's net requirement is zero
          (available stock already covers the forecast), so there is nothing to
          schedule. Without an explicit callout the planner sees only the
          generic "no capacity usage" empty state and reasonably assumes their
          rules didn't apply — so say why plainly and skip the bars/table. */}
      {run && run.lines.length === 0 && (
        <div role="status" className="flex flex-col items-center gap-1.5 rounded-lg border border-primary-200 bg-primary-50 py-14 text-center">
          <p className="text-sm font-medium text-primary-900">No production needed for this forecast.</p>
          <p className="max-w-xl px-4 text-xs text-primary-700">
            Every forecast month's net requirement is zero — available stock (WMS + consignment) already
            covers the forecast, so there is nothing to schedule. This is not a capacity-rule problem:
            your capacity rules only take effect once a product's forecast exceeds its available stock.
          </p>
        </div>
      )}

      {/* Named callout for skipped intent products (design D9) — without
          this a planner sees a run that's simply short some products, with
          no way to tell "not scheduled because no BOM/capacity fits" (a
          real gap) from "not scheduled because it isn't a real material
          yet" (expected, not a gap at all). */}
      {run && skippedIntent.length > 0 && (
        <div role="status" className="rounded-lg border border-warning-line bg-warning-soft px-3 py-2 text-xs text-warning-fg">
          <p className="flex items-center gap-1.5 font-medium">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            {skippedIntent.length} intent product{skippedIntent.length === 1 ? '' : 's'} not scheduled this run:
          </p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {skippedIntent.map((item) => (
              // item.qty is already a number here (summed across this
              // product's months by the aggregation above) — not the raw
              // Decimal-as-string the wire sends per line.
              <li key={item.code}>Not scheduled (intent): {item.name} · {formatQty(item.qty)} kg</li>
            ))}
          </ul>
        </div>
      )}

      {run && noShelfLife.length > 0 && (
        <div role="status" className="rounded-lg border border-warning-line bg-warning-soft px-3 py-2 text-xs text-warning-fg">
          <p className="flex items-start gap-1.5">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>
              <span className="font-medium">
                {noShelfLife.length} product{noShelfLife.length === 1 ? ' has' : 's have'} no shelf life on record and {noShelfLife.length === 1 ? 'is' : 'are'} never built ahead:
              </span>{' '}
              {noShelfLife.join(', ')}
            </span>
          </p>
        </div>
      )}

      {exceptionsQuery.isError && (
        <p role="alert" className="rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          {errorText(exceptionsQuery.error, 'Could not load capacity exceptions — maintenance-week markers below may be incomplete.', isApiError)}
        </p>
      )}

      {comparing && diff && (
        <p
          role="status"
          className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-primary-200 bg-primary-50 px-3 py-2 text-sm text-primary-800"
        >
          {diff.baseline_run_no ? (
            <>
              <span className="font-medium">vs {diff.baseline_run_no}</span>
              <Badge variant="accent">
                {diff.baseline_kind === 'active' ? 'the plan in force'
                  : diff.baseline_kind === 'previous' ? 'the version this replaced'
                    : 'chosen version'}
              </Badge>
              <span>·</span>
              <span>
                {diff.summary.products_changed} product(s) changed across{' '}
                {diff.summary.weeks_changed} week(s)
              </span>
              <span>·</span>
              <span className="font-mono">
                net {Number(diff.summary.total_delta) > 0 ? '+' : ''}
                {formatValue(Number(diff.summary.total_delta))}
              </span>
              {diff.cells.length === 0 && <span>· identical</span>}
            </>
          ) : (
            <span>Nothing to compare against — this is the only plan on file.</span>
          )}
        </p>
      )}

      {isHistorical && (
        <p
          role="status"
          className="flex items-center gap-2 rounded-lg border border-line bg-surface-subtle px-3 py-2 text-sm text-fg-secondary"
        >
          <AlertTriangle aria-hidden className="h-4 w-4 shrink-0" />
          A newer plan group has taken over — this version is read-only. It stays here for
          reference and cannot be made active again.
        </p>
      )}

      {confirmActivate && (
        <ConfirmDialog
          stacked
          tone="primary"
          title="Make this the active plan?"
          confirmLabel="Set as active"
          onClose={() => setConfirmActivate(false)}
          onConfirm={handleSetActive}
          failureFallback="Could not switch the active plan — please retry."
          formatError={(e, fallback) => errorText(e, fallback, isApiError)}
          message={<>
            This rewrites the demand purchasing works from, and the next plan will inherit
            its frozen months from this version.
          </>}
        />
      )}

      {/* The matrix and the rules it was laid out under, side by side. The
          panel sits HERE rather than at page level so the header, pickers and
          alerts above keep the full width -- and so the rules are beside the
          thing they explain. The matrix scrolls horizontally inside its own
          container, so giving up 18rem costs a scroll, not a column. */}
      {run && run.lines.length > 0 && (
        // Below lg the panel goes under the table, full width (ISS-0420).
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start">
        <div className="min-w-0 lg:flex-1">
        <ProductionMatrix
          key={run.id}
          lines={run.lines}
          weekGrid={run.week_grid}
          maintenanceWeekStarts={maintenanceWeekStarts}
          maintenanceDataUnready={exceptionsQuery.isLoading || exceptionsQuery.isError}
          onOpenWeekDrawer={setWeekDrawerTarget}
          materialsByCode={materialsByCode}
          noBomCodes={noBomCodes}
          unitScale={displayUnit === 't' ? 1000 : 1}
          formatValue={formatValue}
          readOnly={isReleased || !canExecute}
          frozenUntilMonth={run.frozen_until_month}
          diffByCell={diffByCell}
          onAdjustCell={handleAdjustCell}
        />
        {/* ISS-0455 C3: numbers unchanged (mps_export.py counts a demand
            month in full in each plan month it spans, on purpose); the note
            says how to read the row. */}
        <p className="mt-2 text-xs text-fg-muted">
          {DEMAND_ROW_NOTE}
        </p>
        </div>
        <PlanningRulesPanel run={run} />
        </div>
      )}

      {pickerLines && (
        <AdjustCellPicker
          lines={pickerLines}
          materialsByCode={materialsByCode}
          formatValue={formatValue}
          onPick={(line) => { setPickerLines(null); setAdjustTarget(line) }}
          onClose={() => setPickerLines(null)}
        />
      )}

      {adjustTarget && runId && run && (
        <AdjustDrawer
          runId={runId}
          line={adjustTarget}
          weekGrid={run.week_grid}
          allLines={run.lines}
          onClose={() => setAdjustTarget(null)}
          onSaved={() => { void invalidateRun() }}
          notifySuccess={msgs.success}
        />
      )}

      {weekDrawerTarget && (() => {
        const weekException = findExistingException(exceptionsQuery.data ?? [], {
          week_start: weekDrawerTarget.week_start, scope_type: 'factory', scope_ref: null, constraint_type: 'max_output_qty',
        })
        // A `max_sku_count` exception that closes this week is a shutdown
        // WeekDrawer does not own (it manages the max_output_qty row only)
        // and cannot undo — it refuses to write rather than adding a second
        // row that says the same thing. Part of the key below for the same
        // reason `weekException` is: this arriving late must remount the
        // drawer, not merely re-render it past its mount-time useState.
        const weekSkuClosure = findSkuClosure(exceptionsQuery.data ?? [], weekDrawerTarget.week_start)
        return (
        <WeekDrawer
          // Round 2 fix: `maintenance`/`reason` are useState, initialized
          // ONCE at mount from `existingException` — but the exceptions
          // query can still be loading (or errored-then-refetched) at the
          // moment this drawer first mounts, racing the much heavier
          // GET /runs/{id}. Without a key, the prop updating later does
          // NOT re-run those initializers, so an already-marked week can
          // mount unchecked/empty-reason and then have Save PATCH
          // `is_active: false` on a week the planner never actually
          // unmarked (same wrong-initial-state class as round 1's finding
          // #3, one tick later). Keying on the resolved row's identity
          // (falling back to a "loading"/"none" sentinel while unresolved)
          // forces React to unmount+remount — not just re-render — once
          // the real exception state lands, so the checkbox/reason always
          // initialize from data that has actually arrived. An effect
          // syncing state on `existingException` changes would also work,
          // but would need its own guard against clobbering an
          // in-progress edit; the key is simpler and has no such edge case
          // (a fresh mount naturally starts from the just-arrived props).
          key={`${weekDrawerTarget.week_start}::${exceptionsQuery.isLoading ? 'loading' : `${weekException?.id ?? 'none'}::${weekSkuClosure?.id ?? 'none'}`}`}
          week={weekDrawerTarget}
          existingException={weekException}
          skuClosure={weekSkuClosure}
          existingExceptionLoading={exceptionsQuery.isLoading}
          existingExceptionError={exceptionsQuery.isError ? errorText(exceptionsQuery.error, 'Could not load this week\'s current exception state.', isApiError) : null}
          canWrite={canWriteParams}
          onClose={() => setWeekDrawerTarget(null)}
          onSaved={() => { void invalidateRun(); void invalidateExceptions() }}
          // Round 1 fix #5a: the toolbar's own Recalculate button already
          // guards on isReleased (a released run 409s recalculate) — the
          // message's action button must match, or the planner gets an error
          // for clicking exactly what this drawer told them to click.
          onRecalculate={isReleased ? undefined : () => { void handleRecalculate() }}
          notifySuccess={msgs.success}
        />
        )
      })()}

      {releaseConfirmOpen && run && releaseSummary && (
        <ConfirmDialog
          stacked
          tone={releaseSummary.gapCount > 0 || !isLatestOutlook ? 'danger' : 'primary'}
          title={`Confirm & Release ${run.run_no}`}
          confirmLabel="Confirm & Release"
          onClose={() => setReleaseConfirmOpen(false)}
          onConfirm={handleConfirmRelease}
          failureFallback="Could not release this run — please retry."
          formatError={(e, fallback) => errorText(e, fallback, isApiError)}
          message={<div className="space-y-2">
            {/* Task 10 (design §8, "one active released plan"): confirm-release
                always overwrites the entire active mrp_demands MPS lineage,
                regardless of which confirmed outlook produced it (T4 dropped
                the single-confirmed-version invariant, so several outlooks
                can be confirmed at once). Releasing a non-latest outlook is
                legitimate (deliberate rollback) so this warns, it does not
                block — the button below stays enabled either way. */}
            {!isLatestOutlook && (
              <p role="alert" className="flex items-start gap-1.5 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-danger-fg">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  This MPS was generated from an older outlook
                  {runVersion ? <> (<strong>{runVersion.version_no}</strong> / anchor <strong>{runVersion.source_anchor_month ?? '—'}</strong>)</> : ''},
                  not the latest. Releasing it will overwrite the active MRP plan with that older forecast.
                </span>
              </p>
            )}
            <p>
              This will release <strong>{releaseSummary.productCount}</strong> product{releaseSummary.productCount === 1 ? '' : 's'} totaling{' '}
              <strong>{formatQty(releaseSummary.totalQty)} kg</strong> into the MRP requirements table, and{' '}
              <strong>{releaseSummary.prebuildCount}</strong> line{releaseSummary.prebuildCount === 1 ? '' : 's'} {releaseSummary.prebuildCount === 1 ? 'is' : 'are'} pre-built early.
            </p>
            <p>This run becomes immutable once released — no further locking, adjusting, or recalculating.</p>
            {releaseSummary.gapCount > 0 && (
              <p className="flex items-start gap-1.5 rounded-md border border-warning-line bg-warning-soft px-3 py-2 text-warning-fg">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>
                  <strong>{releaseSummary.gapCount}</strong> line{releaseSummary.gapCount === 1 ? '' : 's'} {releaseSummary.gapCount === 1 ? 'has' : 'have'} an unresolved capacity gap and will be
                  left out of this release entirely — that demand will not be planned this cycle.
                </span>
              </p>
            )}
          </div>}
        />
      )}

    </div>
  )
}
