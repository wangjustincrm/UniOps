import type { HttpClient } from './ResourceClient'
import type { LiveRule, TableSettingsDoc } from './listMeta'

// `/table-settings?resource=…` (the server's table_settings_router): one list's settings for everyone — the code's
// default, an administrator's saved override (versioned), and the fields a rule may use.

/** A field an in-progress rule may use: one each row carries and the list filters by, with the ops allowed here. */
export interface TableSettingsCandidate {
  name: string
  label: string
  type: string
  ops: LiveRule['op'][]
  enum_values: string[]
  enum_labels?: Record<string, string>
}

export interface TableSettingsRead {
  resource: string
  /** What the list uses now: the saved document when it still fits, else the default. */
  effective: TableSettingsDoc
  default: TableSettingsDoc
  saved: { doc: TableSettingsDoc; version: number; updated_by_name: string | null; updated_at: string | null } | null
  /** The saved document no longer fits the list (a field it lost…): the default applies; the reason says why. */
  stale: boolean
  stale_reason: string | null
  candidates: TableSettingsCandidate[]
}

export interface TableSettingsClient {
  get: (resource: string) => Promise<TableSettingsRead>
  /** `version`: the saved one's (none when nothing is saved yet); a newer one on the server is refused (entity.stale). */
  save: (resource: string, doc: TableSettingsDoc, version?: number) => Promise<TableSettingsRead>
  /** Back to the default. */
  reset: (resource: string, version?: number) => Promise<TableSettingsRead>
}

const path = (resource: string, version?: number) =>
  `/table-settings?resource=${encodeURIComponent(resource)}${version === undefined ? '' : `&version=${version}`}`

export function createTableSettingsClient(http: HttpClient & { delete: <T>(path: string) => Promise<T> }): TableSettingsClient {
  return {
    get: (resource) => http.get<TableSettingsRead>(path(resource)),
    save: (resource, doc, version) => http.put<TableSettingsRead>(path(resource, version), { doc }),
    reset: (resource, version) => http.delete<TableSettingsRead>(path(resource, version)),
  }
}
