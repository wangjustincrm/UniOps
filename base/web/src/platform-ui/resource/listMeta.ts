import type { RecordFilesCapability } from './recordFiles'
import { useQuery } from '@tanstack/react-query'
import type { FilterOp } from './querySpec'
import type { ViewState } from './viewState'

// `GET <resource>/meta` (the back end's ReadOnlyService.meta, design §13.19): built
// on the server from the same declaration the list query uses, so a new
// resource gets its column menus and search panel without UI code.

export type FieldKind = 'text' | 'number' | 'date' | 'datetime' | 'enum' | 'bool' | 'tree'

export interface FieldMeta {
  name: string
  label: string
  type: FieldKind
  enum_values: string[]
  /** An enum's values in words (value → label), where the list declares them: `enumLabel`. */
  enum_labels?: Record<string, string>
  filterable: boolean
  sortable: boolean
  groupable: boolean
  operators: FilterOp[]
  /** Summed in the list's `totals` (the footer and group headers). */
  summable?: boolean
  /** Values of other records are offered while typing (`GET <resource>/suggest`). */
  suggestable?: boolean
  /** Each row carries it: it can be shown as a column. False: a key to filter or sort on only. */
  in_row?: boolean
  /** An amount of money (declared by the list), in the currency of the row's `currency_field`. */
  money?: boolean
  currency_field?: string | null
  /** Its group in the search panel (the server's declaration; "Other" when the list declares none). */
  group?: string
  /** It names a record with a page of its own: the record's type and the row's field holding its key. */
  ref?: { type: string; key: string }
  /** Filed under a tree (type "tree"): the tree's record type key; its client is registered (treeClient.ts). */
  tree?: string
  /** False: this person may see it but not change it (field access, P1.4), with why. */
  editable?: boolean
  reason?: string | null
}

/** An enum value as the user reads it: its declared label, else the value itself. */
export const enumLabel = (field: Pick<FieldMeta, 'enum_labels'> | undefined, v: string): string => field?.enum_labels?.[v] ?? v

/** A field's level for this person (field access, P1.4), when below editable: hidden (left out everywhere), masked
 *  (its mask, never an input, only "is" / "is one of"), read-only (shown as text, with why). */
export type FieldLevelName = 'hidden' | 'masked' | 'read_only'
export interface FieldLevel { level: FieldLevelName; reason: string | null }

/** A system view: declared with the list on the server, not editable. */
export interface SystemView {
  key: string
  name: string
  /** A partial ViewState (what the view sets; the rest is the default). */
  state: Partial<ViewState> & { version: number }
}

export interface ListMeta {
  version: number
  fields: FieldMeta[]
  searchable: boolean
  default_sort: string[]
  views?: SystemView[]
  /** The search panel's groups, in order ("Other" last). */
  groups?: string[]
  /** The periods a date search may name (the server's words). */
  relative_dates?: { value: string; label: string; help: string }[]
  /** Columns only the page has (the server's views may name them beside the fields). */
  client_columns?: string[]
  /** What the list offers, and whether this person may use it (the server still checks each use). */
  capabilities?: ListCapabilities
  /** Per record type the fields name: whether this person may read it (a link is offered only then). */
  refs?: Record<string, { readable: boolean }>
  /** Personal values its answers carry masked (platform/sensitive.py): their path ("email", "ship_to.phone"), kind,
   *  and whether this person may reveal them (the eye, `ResourceClient.reveal`). */
  sensitive?: { path: string; kind: string; revealable: boolean }[]
  /** The declared fields below editable for this person (P1.4): absent, every field is editable as before. */
  field_access?: Record<string, FieldLevel>
  /** What the search box looks in (never a hidden field): its hint. */
  search_fields?: string[]
  /** Of those, the ones matched only by their whole value (sensitive or masked): said so beside the name. */
  search_whole?: string[]
  /** How the list behaves for everyone (the server's table settings: an administrator's saved ones, else the code's). */
  table_settings?: TableSettingsDoc
}

/** A rule of what is "in progress" (the view filter grammar; any rule matching is enough). */
export interface LiveRule {
  field: string
  op: 'eq' | 'in' | 'is_null' | 'not_null'
  value: unknown
}

/** While rows match, the list reads itself again every `every_seconds`; it stops when nothing in progress has changed for
 *  `stop_after_quiet_minutes` (null: no limit). */
export interface LiveSettings {
  in_progress: LiveRule[]
  every_seconds: number
  stop_after_quiet_minutes: number | null
}

/** A list's table settings document (`schema`: its version). Null `live`: nothing is followed. */
export interface TableSettingsDoc {
  schema: number
  live: LiveSettings | null
}

export interface ListCapabilities {
  /** Null: the list has no export. `computed`: the page's own columns the export can write. */
  export: { allowed: boolean; computed: { id: string; label: string }[] } | null
  suggest: boolean
  /** A record's audit history. */
  history?: boolean
  /** A person's files on a record (record_files); null: none, or hidden from this person (no Files tab). */
  attachments?: RecordFilesCapability | null
  /** What a record (or the list as it is filtered) gives as a file. */
  files?: { path: string; media_type: string; over: 'record' | 'list'; allowed?: boolean }[]
  /** "Print / PDF" (documents/printing.py): whether this person may print a record (a stricter key); null / absent:
   *  the list does not print. */
  print?: { path: string; media_type: string; allowed: boolean } | null
  actions: { id: string; allowed: boolean; label?: string; bulk?: boolean; reason?: string; confirm?: string | null; sends?: string | null }[]
  /** Whether this person may create one, and why not (P1.4: a required field they may not set). Absent: no create. */
  create?: { allowed: boolean; reason: string | null }
  /** The list's table settings: whether this person may change them (null / absent: not offered). */
  table_settings?: { allowed: boolean } | null
  /** The record type's workflow (uniops_base/workflow.py), where it has one. */
  workflow?: WorkflowMeta
}

export type StateTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger'

/** One state of a workflow: its badge's tone, its help (the badge's popover), whether it is final, its start-up flags. */
export interface WorkflowState { key: string; label: string; tone: StateTone; help: string; final: boolean; flags: string[] }

/** One transition: from where, to where, whether it needs a reason, and its sentence's parts (the page adds who). */
export interface WorkflowTransition {
  id: string; label: string; from: string[]; to: string; key: string | null
  reason: 'none' | 'optional' | 'required'; confirm: string | null; sends: string | null; system: boolean
  /** It has criteria of its own on Data access, inside the Edit cell. */
  condition?: boolean
  parts: { verb: string; one: string; many: string; from: string[]; criteria: null; reason: 'none' | 'optional' | 'required'
    then: string[]; system: boolean }
}

/** A record type's workflow, as /meta says it (capabilities.workflow). The first state is where a record starts. */
export interface WorkflowMeta { name: string; field: string; states: WorkflowState[]; transitions: WorkflowTransition[] }

/** What a page and its server disagree on about column ids (2026-11-10): the system views' ids that
 *  are neither a field nor a page column, and declared client columns the page lacks. Empty: agreed. */
export function columnMismatch(meta: ListMeta, pageIds: string[],
  composites: Record<string, { fields?: string[]; sortBy?: string }> = {}): string[] {
  const page = new Set(pageIds)
  const fields = new Set(meta.fields.map((f) => f.name))
  const field = (n: string) => meta.fields.find((f) => f.name === n)
  const named = new Set((meta.views ?? []).flatMap((v) => [...(v.state.columns ?? []), ...(v.state.hidden ?? [])]))
  return [
    ...[...named].filter((id) => !page.has(id) && !fields.has(id)).map((id) => `a system view names "${id}", which the page does not have`),
    ...(meta.client_columns ?? []).filter((id) => !page.has(id)).map((id) => `the server expects the page column "${id}"`),
    // A column drawn from several fields (meta.fields): each a field the list filters by; its sortBy one it sorts by.
    ...Object.entries(composites).flatMap(([id, c]) => [
      ...(c.fields ?? []).filter((n) => !field(n)?.filterable).map((n) => `column "${id}" searches "${n}", which the list does not filter by`),
      ...(c.sortBy && !field(c.sortBy)?.sortable ? [`column "${id}" sorts by "${c.sortBy}", which the list does not sort by`] : []),
    ]),
  ]
}

/** What the server says an action sends, if anything (its `sends` in /meta): shown on its button and in its confirmation. */
export function useActionSends(client: { basePath: string; meta: () => Promise<ListMeta> }, actionId: string): string | undefined {
  return useListMeta(client).data?.capabilities?.actions.find((a) => a.id === actionId)?.sends ?? undefined
}

/** The list's metadata; fetched once per resource (it changes with a release). */
export function useListMeta(source: { basePath: string; meta: () => Promise<ListMeta> } | undefined) {
  return useQuery({
    queryKey: ['platform-meta', source?.basePath],
    queryFn: () => source!.meta(),
    enabled: !!source,
    staleTime: Infinity,
  })
}
