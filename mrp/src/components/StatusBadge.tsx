// StatusBadge — domain status -> visual mapping stays in the app (see
// @uniops/shell/ui/badge.tsx comment). Two status domains share this one
// component (design spec §6.6: "bom_type 徽章用统一 StatusBadge"):
//   - forecast version lifecycle (draft -> confirmed -> superseded)
//   - BOM Explorer's bom_type (milling / drymix / packaging / raw /
//     packaging-material) — the values are disjoint from forecast statuses,
//     so both domains live in one lookup table with no ambiguity.
// `raw`/`packaging-material` are never returned in `ExplodeNode.bom_type`
// itself (mdm-api only sets that field on nodes that own an approved BOM —
// see bom_explode.py; a leaf's `bom_type` is always null on the wire).
// pages/bom/bomType.ts derives them client-side from the material code
// prefix for display, mirroring mdm-api's own `_bom_type()`/
// `expected_bom_type()` prefix table (CS/CW/CF/S) plus the two additional
// leaf-only buckets (CR->raw, CP->packaging-material) that table doesn't
// need server-side (those codes never own a BOM, so the backend never
// classifies them) but the design spec's 5-value badge legend calls for.
import { createStatusBadge, type BadgeTone } from '@uniops/shell'

// `released` is an MPS run in force: the version picker calls it "Active",
// and so does the badge (ISS-0452, Cassie 23/12).
export type ForecastVersionStatus = 'draft' | 'confirmed' | 'superseded' | 'released'
// `powdering` replaces the old `milling` label for CS-prefix semi-products,
// and `past` (pasteurization) is derived for materials whose name contains
// "Pasteurized" — both are display-layer classifications applied in
// pages/bom/bomType.ts (the wire bom_type from mdm-api is still milling/
// unknown respectively). `milling` is kept so any un-remapped value still
// renders sanely.
export type BomTypeStatus =
  | 'milling' | 'powdering' | 'drymix' | 'packaging' | 'past' | 'raw' | 'packaging-material'

const LABEL: Record<ForecastVersionStatus | BomTypeStatus, string> = {
  draft: 'Draft',
  confirmed: 'Confirmed',
  released: 'Active',
  superseded: 'Superseded',
  milling: 'Milling',
  powdering: 'Powdering',
  drymix: 'Dry-mix',
  packaging: 'Packaging',
  past: 'Pasteurization',
  raw: 'Raw',
  'packaging-material': 'Packaging Material',
}

const TONE: Record<ForecastVersionStatus | BomTypeStatus, BadgeTone> = {
  draft: 'warning',
  confirmed: 'success',
  released: 'success',
  superseded: 'neutral',
  milling: 'cat4',
  powdering: 'cat4',
  drymix: 'cat2',
  packaging: 'cat8',
  past: 'cat5',
  raw: 'cat1',
  'packaging-material': 'cat7',
}

// Built on the Shell table: an unknown value reads as words, not the raw code.
const shell = createStatusBadge(Object.fromEntries(
  (Object.keys(LABEL) as (ForecastVersionStatus | BomTypeStatus)[]).map((k) => [k, { label: LABEL[k], tone: TONE[k] }]),
))

export function StatusBadge({ status }: { status: string }) {
  return <shell.StatusBadge status={status} dot={false} />
}
