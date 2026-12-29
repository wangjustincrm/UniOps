// The base's identity API (uniops_base/identity), for any module: Users, Roles, a role's permissions, a person's roles
// and who is asking (/me). One factory over the module's own HttpClient, so the paths are relative to its base.
import type { WhyNot } from '../patterns/permissions'
import { createResourceClient, type HttpClient } from '../resource/ResourceClient'
import { createTreeClient } from '../resource/treeClient'

// Mirrors uniops_base/identity/schemas.py.
export interface UserRead {
  id: number
  /** Who the person is everywhere else (the actor's id, /me's user_id). */
  user_id: string
  login: string
  display_name: string
  email: string | null
  active: boolean
  /** Asked for the e-mailed sign-in code when the company's mode is "per user" (set on the Sign-in tab). */
  ask_sign_in_code?: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
export interface UserCreate { login: string; display_name: string; email: string | null }
export interface UserUpdate { display_name: string; email: string | null; active: boolean }

export interface RoleRead {
  id: number
  key: string
  label: string
  description: string | null
  system: boolean
  /** Given to every new user when the user is created. */
  is_default: boolean
  /** The network zone its keys count from (null: anywhere); changed with changeRoleZone. */
  zone: string | null
  active: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
export interface RoleCreate { key: string; label: string; description: string | null; is_default: boolean }
export interface RoleUpdate { label: string; description: string | null; is_default: boolean }

/** One grant, live or revoked: who granted it and when, who revoked it and when. */
export interface GrantRow {
  id: number
  granted_at: string
  granted_by_name: string
  revoked_at: string | null
  revoked_by_name: string | null
}
export interface PermissionGrant extends GrantRow { key: string; label: string | null }
export interface RolePermissions { role_id: number; role_active: boolean; role_zone: string | null; keys: string[]; history: PermissionGrant[] }
export interface UserRoleGrant extends GrantRow { role_id: number; role_key: string; role_label: string; role_active: boolean }
export interface UserRoles { user_id: number; live: UserRoleGrant[]; history: UserRoleGrant[] }
/** P1.3 slice 4: a provider account that signs a person in (live) or did (unlinked); the reasons as given. */
export interface SignInAccount extends GrantRow { issuer: string; subject: string; reason: string | null; revoke_reason: string | null }
export interface SignInAccounts { user_id: number; live: SignInAccount[]; history: SignInAccount[] }
/** A live session as an administrator sees it (never its cookie). `ends_at`: the sooner of idle and absolute. */
/** Where the provider is hosted (identity.users.unlock): whether the person is locked out now, their locks and the
 *  administrators' unlocks, newest first. */
export interface SignInLock {
  user_id: number; locked_until: string | null
  locks: { locked_at: string; until: string; unlocked_at: string | null }[]
  unlocks: { at: string; by_name: string; reason: string }[]
}
/** The sign-in provider's read-only screen (identity.provider.read): its signing keys (never a private part) and its
 *  clients (never a secret). `rotating`: the keys rotate (a key-encryption key is set where it is hosted). */
export interface ProviderKey {
  kid: string; state: 'next' | 'current' | 'previous' | 'dropped'; created_at: string | null; signs_from: string | null
  signs_until: string | null; published_until: string | null; kind: 'first' | 'schedule' | 'administrator'
}
export interface ProviderClientRead {
  client_id: string; name: string; redirect_uris: string[]; post_logout_redirect_uris: string[]; backchannel_logout_uri: string | null
}
export interface ProviderRead {
  issuer: string; rotating: boolean; rotate_days: number; publish_ahead_seconds: number; keep_seconds: number
  keys: ProviderKey[]; clients: ProviderClientRead[]
}
/** "Send a password link" (identity.users.password_link): where it went (masked) and until when it works. */
export interface PasswordLinkSent { user_id: number; sent_to: string; expires_at: string }
/** Who is asked for the e-mailed sign-in code (identity/provider/sign_in_code.py). */
export type SignInCodeModeName = 'off' | 'per_user' | 'everyone'
export interface SignInCodeMode {
  mode: SignInCodeModeName
  /** The server's IDENTITY_EMAIL_CODE: off there, nobody is asked whatever the mode. */
  server_allows: boolean
  effective: SignInCodeModeName
}
export interface PersonSignInCode {
  user_id: number
  /** The person's flag ("Ask for a sign-in code"). */
  ask: boolean
  /** Whether they are asked now: the server, the company's mode, the flag. */
  asked: boolean
  mode: SignInCodeModeName
  server_allows: boolean
  /** Asked without one, they are refused at sign-in. */
  has_email: boolean
}
export interface LiveSignInSession { started_at: string; last_seen_at: string; ends_at: string; ip: string | null; browser: string | null; login_as: boolean }
export interface SignInSessions {
  user_id: number; live: LiveSignInSession[]
  /** Every "Sign out everywhere", newest first. */
  signed_out: { at: string; by_name: string; reason: string; sessions: number }[]
}
/** One key of the permission tree. A key whose feature is off is not in the tree at all. `held`: whether the person
 *  asking holds it — only a held key may be given (the server refuses the rest). */
export interface PermissionNode {
  key: string; label: string; parent: string | null; requires_feature: string | null
  /** The network zones it counts from (its definition's floor; null: anywhere). */
  zones: string[] | null
  /** Broader keys that include it: who holds one of them holds this one too, granted or not. */
  included_in?: KeyRef[]
  held: boolean; children: PermissionNode[]
}
/** A permission key and its label. */
export interface KeyRef { key: string; label: string }
/** A key included in broader ones, in words (null: none). */
export function includedWords(refs?: KeyRef[]): string | null {
  if (!refs?.length) return null
  const names = refs.map((r) => `“${r.label}”`).join(' or ')
  return `Included in ${names}: whoever holds ${refs.length > 1 ? 'one of them' : 'it'} holds this one too.`
}
/** A delta: keys to grant, keys to revoke; every other key is untouched. */
export interface PermissionChanges { add: string[]; remove: string[] }
/** Where a person's key comes from: a direct grant, a role, or a role of an organization unit they are in or below
 *  (`org_unit_*`: the unit carrying the role). A role counts only from `role_zone`, when it has one. */
export interface KeySource {
  kind: 'direct' | 'role' | 'org_unit'; role_id: number | null; role_label: string | null; role_zone: string | null
  org_unit_id?: number | null; org_unit_name?: string | null
}
export interface UserKey { key: string; label: string | null; direct_grant_id: number | null; sources: KeySource[] }
export interface UserPermissions { user_id: number; user_active: boolean; keys: UserKey[]; history: PermissionGrant[] }
export interface PermissionGroup { name: string; label: string; permissions: PermissionNode[] }
/** A declared key no active person holds (identity/upgrade.py): a release added it and nobody has been given it. */
/** `offer`: the active roles whose declared starting set has the key and that lack it ("Give to a role…" applies it
 *  there); empty: only a release can give it. */
export interface UnheldKey { key: string; label: string; group: string; group_label: string; parent: string | null; parent_label: string | null; offer?: OfferedRole[] }
export interface OfferedRole { id: number; key: string; label: string }
/** GET /identity/roles/{id}/starting-set: the keys the code declares for the role and the role lacks (`declared`:
 *  the code declares a starting set for it at all). */
export interface StartingSet { role_id: number; role_key: string; version: number; declared: boolean; missing: { key: string; label: string }[] }
/** Apply the starting set: all missing keys (`keys` left out) or the ones named, with a reason. */
export interface ApplyStartingSet { reason: string; base_version?: number; keys?: string[] }
/** An active role no active person gets, directly or through a unit. */
export interface RoleNobodyHas { id: number; key: string; label: string; system: boolean; is_default: boolean }
export interface Unheld { keys: UnheldKey[]; roles: RoleNobodyHas[] }
/** Where a request comes from, as the server resolved it: its address, the edge's entry point it came in through
 *  (null: none trusted) and the network zones it is in. `override`: the server takes a pretended address (a dev
 *  stack's peer override): only then may a page offer to pick one. */
export interface RequestNetwork { ip: string | null; ingress?: string | null; zones: string[]; override?: boolean }
/** GET /me: who is asking and every key that counts for them (BaseApp.me_router); `elsewhere`: the keys they hold
 *  that do not count from this network, with the zones they count from. */
export interface IdentityMe {
  user_id: string; name: string; permissions: string[]
  /** The names of the roles that give a key from here, in plain words (BaseApp `roles`; absent: not wired). */
  roles?: string[]
  network?: RequestNetwork; elsewhere?: Record<string, string[]>
  /** A Login-as session: the real person behind this one, and when it ends (null / absent: none). */
  impersonator?: Impersonator | null
}
export interface Impersonator { user_id: string; name: string; session_id: string; expires_at: string }
/** A Login-as session as started: send `session_id` in X-Impersonation on every request until it ends. */
export interface ImpersonationStarted {
  session_id: string; expires_at: string; target_name: string
  /** The person's record (Users): where "End this session" returns (ux §7 M3). */
  target_id: number
}
/** The query key of client.myImpersonation: the banner and the Users page share it (one request, one answer). */
export const IMPERSONATION_MINE_KEY = ['identity', 'impersonation', 'mine'] as const
/** The caller's live Login-as session, asked from any tab (one that does not hold it too): no session id in it. */
export interface ImpersonationMine { target_id: number; target_name: string; started_at: string; expires_at: string }
export interface ImpersonationRead {
  id: string; actor_user_id: string; actor_name: string; target_user_id: string; target_name: string; reason: string
  started_at: string; expires_at: string; ended_at: string | null; end_cause: string | null
}
/** The header a module's HttpClient sends a Login-as session in (P1.3: in the token instead). */
export const IMPERSONATION_HEADER = 'X-Impersonation'

/** The shell's `whyNot` from /me: a key held elsewhere says where it counts and where this request came from. */
export function whyNotFromMe(me: Pick<IdentityMe, 'network' | 'elsewhere'>): WhyNot {
  const via = me.network?.ingress ? ` via ${me.network.ingress}` : ''
  const from = `${me.network?.ip ?? 'an unknown address'}${via}`
  return (key) => {
    const zones = me.elsewhere?.[key]
    return zones?.length ? `Available only from ${zones.join(' or ')}; this connection came from ${from}.` : null
  }
}

/** A person in an organization unit (seen from the unit, or from the person). */
export interface OrgUnitMemberGrant extends GrantRow {
  org_unit_id: number; org_unit_code: string | null; org_unit_name: string
  /** "North › Toronto": the unit and the units above it. */
  org_unit_path: string; org_unit_active: boolean
  user_id: number; user_login: string; user_name: string; user_active: boolean
  /** Manages the unit (and the units below it): the variables "Units I manage" and "People I manage". */
  manager?: boolean
}
export interface OrgUnitRoleGrant extends GrantRow { role_id: number; role_key: string; role_label: string; role_active: boolean; role_zone: string | null }
/** A role a unit above gives to this unit's members. */
export interface InheritedRole { org_unit_id: number; org_unit_name: string; role_id: number; role_label: string; role_zone: string | null }
export interface OrgUnitMembers { org_unit_id: number; org_unit_active: boolean; live: OrgUnitMemberGrant[]; history: OrgUnitMemberGrant[] }
export interface OrgUnitRoles {
  org_unit_id: number; org_unit_active: boolean; live: OrgUnitRoleGrant[]; history: OrgUnitRoleGrant[]; inherited: InheritedRole[]
}
/** A typed attribute a unit may carry (a region, …): what a rule's "My unit's …" reads. */
export interface UnitAttributeType {
  name: string; label: string; kind: 'tree' | 'text' | 'enum'; tree: string | null; variable: string; variable_label: string
  choices: RuleChoice[]
}
export interface UnitAttributeValueRead {
  name: string; label: string; kind: string; value: number | string | null; value_label: string | null
  /** Set on this unit (else from the nearest unit above, `from`). */
  own: boolean; from: { id: number; name: string | null } | null
}
export interface UnitAttributes {
  org_unit_id: number; org_unit_active: boolean; values: UnitAttributeValueRead[]
  history: (GrantRow & { name: string; value: number | string | null })[]
}
/** "Why can't X see row Y": per source of the key, its blocks and the first part that is false, in words. */
export interface ExplainBlock { cell: string; label: string | null; mode: string; admits: boolean; why: string | null }
export interface ExplainSource {
  kind: 'direct' | 'role' | 'org_unit'; name: string; role_label: string | null; org_unit_name: string | null
  role_zone: string | null; counts_here: boolean; admits: boolean; blocks: ExplainBlock[]; why?: string
}
export interface DataExplanation {
  person: string; user_id: number; record_type: string; record_label: string; record_id: number; action: ScopeAction
  key: string; key_label: string; sees: boolean; network: string[]; sources: ExplainSource[]; summary: string
  /** The asker's own network now (UX round 4 M6: `network` is the one the answer is for, chosen or this). */
  network_here?: string[]
  /** Asked with a field (P1.4): why they see it as they do — each source's level and whether it counts from here. */
  field?: { name: string; label: string; level: string; level_words: string; summary: string
    sources: { name: string; key: 'read' | 'write'; level: string; words?: string; counts_here: boolean; role_zone: string | null }[] }
}
export interface UserOrgUnits { user_id: number; live: OrgUnitMemberGrant[]; history: OrgUnitMemberGrant[] }

// ── data access (P1.2): mirrors uniops_base/identity/data_rules.py ──
export type RuleOperand = unknown
/** One condition node: {all: [...]}, {any: [...]}, {not: node} or {field, op, value}. */
export type RuleNode = { all: RuleNode[] } | { any: RuleNode[] } | { not: RuleNode } | RuleAtom
export interface RuleAtom { field: string; op: string; value?: RuleOperand }
export interface RuleVariable { name: string; label: string; many: boolean; ops: string[] }
export interface RuleChoice { value: string | number; label: string; depth?: number }
export interface RuleFieldInfo {
  name: string; label: string; kind: string; tree: string | null; ops: string[]; choices: RuleChoice[]; variables: RuleVariable[]
  /** scope: which rows (judged by the row after a change); state: where a row stands (judged by the row before it). */
  role?: 'scope' | 'state'
  /** A field of a related record (one hop): that record type's key. */
  through?: string | null
  /** A number that is money: its currency (ISO code); shown with it, to the cent. */
  currency?: string | null
  /** The note under the field in the criteria editor. */
  help?: string | null
}
/** A transition with criteria of its own (`Transition(condition=True)`): `move:<workflow>.<transition>`. */
export type MoveAction = `move:${string}`
export type ScopeAction = 'read' | 'write' | 'delete' | 'export' | MoveAction
/** `label` and `verb`: a transition's own words ("Approve", "approve"). */
export interface RuleAction { action: ScopeAction; key: string | null; key_label: string | null; live: boolean; label?: string; verb?: string }
export interface DataRuleType { key: string; label: string; module: string; actions: RuleAction[]; fields: RuleFieldInfo[] }
export type CellMode = 'all' | 'conditions' | 'none'
/** A cell's mode on the matrix: Edit, Delete and Export may also be `same` (Same as View: no rule of their own). */
export type ScopeMode = CellMode | 'same'
export interface DataRuleBlock {
  id: number; mode: CellMode; condition: RuleNode | null; label: string | null
  /** Slice 3: the zones it counts from, the export cap, the window (also as business days; until inclusive) and where
   *  the window stands now. */
  zones?: string[] | null; max_rows?: number | null; valid_from?: string | null; valid_until?: string | null
  valid_from_day?: string | null; valid_until_day?: string | null; days_left?: number | null
  status?: 'active' | 'pending' | 'expired'
  created_at: string; created_by_name: string; revoked_at: string | null; revoked_by_name: string | null
}
export interface DataCellRead {
  record_type: string; action: string; key: string; key_label: string | null
  /** Whether the owner gives the action's key: only then do its rules count. */
  gives_key: boolean
  blocks: DataRuleBlock[]; history: DataRuleBlock[]
}
export type DataRuleOwner = 'role' | 'org_unit'
export interface DataCells { owner: DataRuleOwner; owner_id: number; owner_label: string; owner_active: boolean; cells: DataCellRead[] }
export interface DataCellChange { mode: CellMode; condition: RuleNode | null; reason: string }
/** A preview's count. View: `rows` of the `of` rows you can see. Edit, Delete, Export (`action`): counted inside View:
 *  for a person (`within` theirs) of the rows they see; as you (`within` yours) of the rows this owner shows you. */
export interface DataPreview { rows: number; of: number; for?: string | null; action?: ScopeAction; within?: 'theirs' | 'yours' }
export interface Holder {
  id: number; login: string; display_name: string; active: boolean; direct: boolean
  via: { org_unit_id: number; org_unit_name: string; member_of: string | null }[]
}
/** What a change of several people's role did, person by person (refused: the single grant's code and words). */
export interface PeopleChanged {
  role_id: number
  results: { user_id: number; status: 'done' | 'refused'; code: string | null; message: string | null }[]
  counts: { done: number; refused: number }
}

// ── the role screen's one matrix (role-management-ux.md) ──
export type Verb = 'view' | 'create' | 'edit' | 'delete' | 'export'
export type AccessOwner = 'role' | 'org_unit' | 'user'
/** Why you cannot change something, before you try (the server still decides on save). */
export interface AccessLock { code: string; message: string }
export interface AccessSource {
  kind: 'direct' | 'role' | 'org_unit'; role_id?: number | null; role_label: string | null; role_zone: string | null
  org_unit_id?: number | null; org_unit_name?: string | null
  /** A person's matrix: whether this source counts from where you are now. */
  counts_here?: boolean
}
export interface AccessKeyCell {
  key: string; key_label: string; given: boolean; parent: string | null
  /** Why you cannot give it, or take it away when given (both need holding it; a key whose feature is off is taken
   *  away freely). */
  lock: AccessLock | null
  /** The other verbs this key also gives (one permission, two cells). */
  shared_with?: Verb[]
  /** A unit's or a person's matrix: where the key comes from. */
  sources?: AccessSource[]
  /** Broader keys that include it (who holds one of them holds this one too). */
  included_in?: KeyRef[]
}
export interface AccessMoreKey extends AccessKeyCell { depth: number }
export interface AccessScope {
  mode: CellMode; blocks: DataRuleBlock[]; lock: AccessLock | null
  /** Your own Read of the type: All, or the conditions you may start from. */
  yours?: { all: boolean; conditions: RuleNode[] }
  /** Edit (write), Delete and Export rows, for the verbs the entity offers (p1-2-data-rules.md §3.3): each narrows
   *  View; `same` is no rule of its own. Empty on a person's matrix (View rows only). */
  actions?: Partial<Record<Exclude<ScopeAction, 'read'>, AccessActionScope>>
  /** The workflow transitions with criteria of their own: each narrows Edit (`same`: Same as Edit), its rows in
   *  `actions` under its action. */
  moves?: AccessMove[]
  /** A person's matrix: each source that gives View, with its rows; direct_only: only a direct key (no rows). */
  sources?: (AccessSource & { blocks: DataRuleBlock[] })[]
  direct_only?: boolean
}
/** A transition's own row: its words, and the key that gives it. */
export interface AccessMove { action: MoveAction; label: string; verb: string; key: string; key_label: string }
export interface AccessActionScope {
  mode: ScopeMode; blocks: DataRuleBlock[]
  /** A person's matrix: each source that gives the action's key, with its rows of the action. */
  sources?: (AccessSource & { blocks: DataRuleBlock[] })[]
  /** Your own cell for the action: All, or the conditions you may start from. */
  yours?: { all: boolean; conditions: RuleNode[] }
}
export interface AccessEntity {
  record_type: string; label: string; children: string[]
  cells: Record<Verb, AccessKeyCell | null>
  /** The View rows of an entity that opted in to data rules (null: no rows to choose). */
  scope: AccessScope | null
  /** Field access (P1.4): the entity's declared fields — a role's or a unit's own level (null: Default), or a
   *  person's level here with its sources. Absent: the entity declares none (or you may not see data access). */
  fields?: AccessFieldRow[]
}
export type FieldLevelKey = 'hidden' | 'masked' | 'read_only' | 'editable'
/** One source of a person's level: the read or the write key, from a role, a unit or directly. */
export interface FieldSource {
  key: 'read' | 'write'; kind: 'direct' | 'role' | 'org_unit'; role_label: string | null; org_unit_name: string | null
  role_zone: string | null; counts_here: boolean; level: FieldLevelKey
  /** What it gives, in words that agree with the level ("Visible; no Edit key, so read-only"). */
  words?: string
}
export interface AccessFieldRow {
  name: string; label: string; default: FieldLevelKey
  /** A role's or unit's own setting (null: Default); a person's level from here. */
  level: FieldLevelKey | null
  /** A role's or unit's: may it be masked (a sensitive field), and your own level (what you may set up to). */
  masked_allowed?: boolean; yours?: FieldLevelKey
  /** A person's: each source of the read or write key, its level and whether it counts from here. */
  sources?: FieldSource[]
}
export interface FieldChange { record_type: string; field: string; level: FieldLevelKey | null }
export interface AccessModule { name: string; label: string; system: boolean; entities: AccessEntity[]; more: AccessMoreKey[] }
export interface AccessRead {
  owner: AccessOwner; owner_id: number; owner_label: string; owner_key: string; owner_active: boolean; version: number
  zone?: string | null; is_default?: boolean; system?: boolean; zones: string[]
  locks: { keys: AccessLock | null; zone: AccessLock | null; default: AccessLock | null }
  scopes_shown: boolean; modules: AccessModule[]; unknown: string[]
  roles?: { id: number; label: string }[]
}
/** One block of a change: its rows (null for All) and limits (days: YYYY-MM-DD, until inclusive). */
export interface RuleBlockIn {
  condition: RuleNode | null; label?: string | null; zones?: string[] | null; valid_from?: string | null; valid_until?: string | null
  max_rows?: number | null
}
export interface ScopeChange { record_type: string; action: ScopeAction; mode: ScopeMode; condition: RuleNode | null; blocks?: RuleBlockIn[] }
export interface RoleAccessChange {
  reason: string; base_version: number; keys?: PermissionChanges; scopes?: ScopeChange[]
  /** Sent: changed (null: anywhere). */
  zone?: string | null
  is_default?: boolean
  fields?: FieldChange[]
}
/** One refused part of a save (role_access.refused's details.cells). */
export interface AccessRefusal {
  part: 'key' | 'keys' | 'scope' | 'zone' | 'default' | 'field'; key?: string; record_type?: string; action?: string; field?: string
  code: string; message: string; details?: Record<string, unknown>
}

/** The identity screens send deltas (PATCH): the module's client must offer `patch` (createHttpClient does). */
export type IdentityHttp = HttpClient & { patch: NonNullable<HttpClient['patch']> }

export function createIdentityClient(http: IdentityHttp) {
  return {
    users: createResourceClient<UserRead, UserCreate, UserUpdate>(http, '/identity/users'),
    roles: createResourceClient<RoleRead, RoleCreate, RoleUpdate>(http, '/identity/roles'),
    me: () => http.get<IdentityMe>('/me'),
    permissionTree: () => http.get<PermissionGroup[]>('/identity/permissions'),
    /** Keys nobody holds and roles nobody has (identity.roles.manage): worked out, never stored. */
    unheld: () => http.get<Unheld>('/identity/unheld'),
    startingSet: (roleId: number) => http.get<StartingSet>(`/identity/roles/${roleId}/starting-set`),
    applyStartingSet: (roleId: number, body: ApplyStartingSet) => http.post<StartingSet>(`/identity/roles/${roleId}/starting-set`, body),
    rolePermissions: (id: number) => http.get<RolePermissions>(`/identity/roles/${id}/permissions`),
    changeRolePermissions: (id: number, changes: PermissionChanges) => http.patch<RolePermissions>(`/identity/roles/${id}/permissions`, changes),
    /** Where the role's keys count from (null: anywhere). */
    changeRoleZone: (id: number, zone: string | null) => http.patch<RoleRead>(`/identity/roles/${id}/zone`, { zone }),
    /** The configured network zones (what a role's zone may be). */
    network: () => http.get<{ zones: string[] }>('/identity/network'),
    userPermissions: (id: number) => http.get<UserPermissions>(`/identity/users/${id}/permissions`),
    changeUserPermissions: (id: number, changes: PermissionChanges) => http.patch<UserPermissions>(`/identity/users/${id}/permissions`, changes),
    resetUserPermissions: (id: number) => http.post<UserPermissions>(`/identity/users/${id}/permissions/reset`),
    userRoles: (id: number) => http.get<UserRoles>(`/identity/users/${id}/roles`),
    grantRole: (id: number, roleId: number) => http.post<UserRoles>(`/identity/users/${id}/roles`, { role_id: roleId }),
    revokeRole: (id: number, grantId: number) => http.post<UserRoles>(`/identity/users/${id}/roles/${grantId}/revoke`),
    /** Security review #6: several people given a role or taken off it at once, each through a single grant's checks. */
    addRolePeople: (roleId: number, userIds: number[]) => http.post<PeopleChanged>(`/identity/roles/${roleId}/people/add`, { user_ids: userIds }),
    removeRolePeople: (roleId: number, userIds: number[]) => http.post<PeopleChanged>(`/identity/roles/${roleId}/people/remove`, { user_ids: userIds }),
    /** Every active person's keys and where each comes from (identity.users.read + identity.roles.read), kept on the
     *  audit log. */
    downloadAccess: async () => {
      if (!http.download) throw new Error('this API client cannot download files')
      await http.download('/identity/access.csv', 'access.csv')
    },
    /** P1.3 slice 4 (identity.users.sign_in / identity.users.sessions): every change takes a reason. */
    signInAccounts: (id: number) => http.get<SignInAccounts>(`/identity/users/${id}/sign-in-accounts`),
    linkAccount: (id: number, issuer: string, subject: string, reason: string) =>
      http.post<SignInAccounts>(`/identity/users/${id}/sign-in-accounts`, { issuer, subject, reason }),
    /** `signOut`: also sign the person out everywhere, with the same reason (needs identity.users.sessions too). */
    unlinkAccount: (id: number, accountId: number, reason: string, signOut = false) =>
      http.post<SignInAccounts>(`/identity/users/${id}/sign-in-accounts/${accountId}/unlink`, { reason, sign_out: signOut }),
    /** Unlock (identity.users.unlock, only where the provider is hosted): every change takes a reason. */
    signInLock: (id: number) => http.get<SignInLock>(`/identity/users/${id}/sign-in-lock`),
    unlock: (id: number, reason: string) => http.post<SignInLock>(`/identity/users/${id}/unlock`, { reason }),
    provider: () => http.get<ProviderRead>('/identity/provider'),
    rotateKey: (reason: string) => http.post<ProviderRead>('/identity/provider/keys/rotate', { reason }),
    sendPasswordLink: (id: number, reason: string) => http.post<PasswordLinkSent>(`/identity/users/${id}/password-link`, { reason }),
    /** The company's sign-in code mode (identity.provider.read; changed with identity.provider.sign_in_code). */
    signInCodeMode: () => http.get<SignInCodeMode>('/identity/sign-in-code'),
    setSignInCodeMode: (mode: SignInCodeModeName, reason: string) => http.put<SignInCodeMode>('/identity/sign-in-code', { mode, reason }),
    /** A person's flag (identity.users.read; set with identity.users.manage). */
    personSignInCode: (id: number) => http.get<PersonSignInCode>(`/identity/users/${id}/sign-in-code`),
    setPersonSignInCode: (id: number, ask: boolean, reason: string) =>
      http.put<PersonSignInCode>(`/identity/users/${id}/sign-in-code`, { ask, reason }),
    /** Your own: anyone signed in may see it and turn it on (never off). */
    mySignInCode: () => http.get<PersonSignInCode>('/identity/me/sign-in-code'),
    askMeForSignInCode: () => http.put<PersonSignInCode>('/identity/me/sign-in-code', {}),
    signInSessions: (id: number) => http.get<SignInSessions>(`/identity/users/${id}/sessions`),
    signOutEverywhere: (id: number, reason: string) =>
      http.post<SignInSessions>(`/identity/users/${id}/sessions/sign-out-everywhere`, { reason }),
    /** The organization units as a tree (the base tree API). */
    orgUnits: createTreeClient(http, '/identity/org-units'),
    orgUnitMembers: (id: number) => http.get<OrgUnitMembers>(`/identity/org-units/${id}/members`),
    addOrgUnitMember: (id: number, userId: number) => http.post<OrgUnitMembers>(`/identity/org-units/${id}/members`, { user_id: userId }),
    removeOrgUnitMember: (id: number, grantId: number) => http.post<OrgUnitMembers>(`/identity/org-units/${id}/members/${grantId}/revoke`),
    /** Make a member the unit's manager, or not (identity.org_units.members; refused if a rule names the managers'
     *  variables and you lack All there). */
    setOrgUnitManager: (id: number, grantId: number, manager: boolean) =>
      http.put<OrgUnitMembers>(`/identity/org-units/${id}/members/${grantId}/manager`, { manager }),
    unitAttributeTypes: () => http.get<UnitAttributeType[]>('/identity/unit-attributes'),
    orgUnitAttributes: (id: number) => http.get<UnitAttributes>(`/identity/org-units/${id}/attributes`),
    /** A unit's attribute (null: clear it here, so the nearest unit above counts). */
    setOrgUnitAttribute: (id: number, name: string, value: number | string | null) =>
      http.put<UnitAttributes>(`/identity/org-units/${id}/attributes/${name}`, { value }),
    /** Why a person can (not) see, edit, delete or export a row (asked of a row you see, of a person whose keys you hold). */
    explainDataRule: (userId: number, recordType: string, recordId: number, action: ScopeAction = 'read', field?: string | null,
      zones?: string[] | null) =>
      http.post<DataExplanation>('/identity/data-rules/explain', { user_id: userId, record_type: recordType, record_id: recordId, action,
        ...(field ? { field } : {}), ...(zones ? { zones } : {}) }),
    orgUnitRoles: (id: number) => http.get<OrgUnitRoles>(`/identity/org-units/${id}/roles`),
    addOrgUnitRole: (id: number, roleId: number) => http.post<OrgUnitRoles>(`/identity/org-units/${id}/roles`, { role_id: roleId }),
    removeOrgUnitRole: (id: number, grantId: number) => http.post<OrgUnitRoles>(`/identity/org-units/${id}/roles/${grantId}/revoke`),
    userOrgUnits: (id: number) => http.get<UserOrgUnits>(`/identity/users/${id}/org-units`),
    joinOrgUnit: (id: number, unitId: number) => http.post<UserOrgUnits>(`/identity/users/${id}/org-units`, { org_unit_id: unitId }),
    leaveOrgUnit: (id: number, grantId: number) => http.post<UserOrgUnits>(`/identity/users/${id}/org-units/${grantId}/revoke`),
    /** Login-as (R11): needs identity.users.impersonate, a reason, and a person holding no key you lack. */
    impersonate: (id: number, reason: string) => http.post<ImpersonationStarted>(`/identity/users/${id}/impersonate`, { reason }),
    /** "Back to my account": ends the caller's Login-as session. */
    endImpersonation: () => http.post<{ ended: number }>('/identity/impersonation/end'),
    /** The caller's live Login-as session wherever it runs (null: none) — no key; for every tab's banner (ux §7 H5). */
    myImpersonation: () => http.get<ImpersonationMine | null>('/identity/impersonation/mine'),
    impersonations: () => http.get<ImpersonationRead[]>('/identity/impersonations'),
    /** Data access (P1.2): the opted-in entities, their rule fields, operators, variables and choices. */
    dataRuleTypes: () => http.get<DataRuleType[]>('/identity/data-rules/types'),
    dataCells: (owner: DataRuleOwner, id: number) =>
      http.get<DataCells>(`/identity/${owner === 'role' ? 'roles' : 'org-units'}/${id}/data-rules`),
    /** A cell's new state: its live blocks retired and the new one added (none: retired only), with a reason. */
    setDataCell: (owner: DataRuleOwner, id: number, recordType: string, action: string, change: DataCellChange) =>
      http.put<DataCells>(`/identity/${owner === 'role' ? 'roles' : 'org-units'}/${id}/data-rules/${recordType}/${action}`, change),
    /** How many rows a block gives: View's of the rows you can see; Edit's, Delete's, Export's inside View (a person's
     *  own View when `forUser`). */
    previewDataCell: (owner: DataRuleOwner, id: number, recordType: string, mode: CellMode, condition: RuleNode | null, forUser?: number | null,
      action: ScopeAction = 'read') =>
      http.post<DataPreview>('/identity/data-rules/preview', { owner, owner_id: id, record_type: recordType, mode, condition,
        ...(forUser != null ? { for_user: forUser } : {}), ...(action !== 'read' ? { action } : {}) }),
    /** Who holds a role (directly or through units), or who is in a unit or below it. */
    holders: (owner: DataRuleOwner, id: number) =>
      http.get<Holder[]>(`/identity/${owner === 'role' ? 'roles' : 'org-units'}/${id}/holders`),
    /** The role screen's matrix: a role's, a unit's or a person's access in one read. */
    access: (owner: AccessOwner, id: number) =>
      http.get<AccessRead>(`/identity/${owner === 'role' ? 'roles' : owner === 'org_unit' ? 'org-units' : 'users'}/${id}/access`),
    /** A role's whole change as one (keys, rows, zone, Default), with a reason and the version it started from. */
    changeRoleAccess: (id: number, change: RoleAccessChange) => http.patch<AccessRead>(`/identity/roles/${id}/access`, change),
    changeUnitAccess: (id: number, change: { reason: string; base_version: number; scopes: ScopeChange[]; fields?: FieldChange[] }) =>
      http.patch<AccessRead>(`/identity/org-units/${id}/access`, change),
    /** A new role with the same keys, zone and rows (never Default). */
    cloneRole: (id: number, body: { key: string; label: string; reason: string }) =>
      http.post<{ id: number; key: string; label: string; version: number }>(`/identity/roles/${id}/clone`, body),
  }
}
export type IdentityClient = ReturnType<typeof createIdentityClient>

/** The identity service's refusals in the screens' words. `{keys}` is filled from the refusal's details (errorText). */
export const IDENTITY_ERRORS: Record<string, string> = {
  'impersonation.self': 'You cannot log in as yourself.',
  'sign_in.self': 'You cannot change your own sign-in: another administrator has to.',
  'sign_in.escalation': 'This person holds permissions you do not hold, so you cannot change their sign-in: {keys}.',
  'user.lock_self': 'You cannot unlock yourself: another administrator has to.',
  'sign_in_code.self': 'You cannot stop being asked for a sign-in code yourself: another administrator has to.',
  'sign_in_code.escalation': 'This person holds permissions you do not hold: you cannot stop asking them for a sign-in code.',
  'sign_in_code.no_email': 'There is no e-mail address for your sign-in code. Ask an administrator to add one first.',
  'user.lock_escalation': 'This person holds permissions you do not hold, so you cannot unlock them: {keys}.',
  'user.not_locked': 'This person is not locked out (any more).',
  'user.password_link_self': 'You cannot send yourself a password link: another administrator has to.',
  'user.password_link_escalation': 'This person holds permissions you do not hold, so you cannot send them a password link: {keys}.',
  'user.email_escalation': 'This person holds permissions you do not hold, so you cannot change their e-mail address: {keys}.',
  'user.no_email': 'This person has no e-mail address: add one first.',
  'mail.unavailable': 'No mail can be sent from here, so the link cannot be sent.',
  'mail.not_sent': 'The mail could not be sent. Try again later.',
  'provider.key_pending': 'A next key is already waiting to sign (see the list): rotate again after it signs.',
  'provider.not_rotating': 'The keys do not rotate here: no key-encryption key is set.',
  'provider.not_hosted': 'The sign-in provider is not hosted here.',
  'sign_in.reason_required': 'Say why first.',
  'sign_in.account_taken': 'This account already signs someone in. Unlink it there first.',
  'sign_in.account_unlinked': 'This account is already unlinked.',
  'impersonation.escalation': 'This person holds permissions you do not hold, so you cannot log in as them: {keys}.',
  'impersonation.nested': 'You are already logged in as someone, maybe in another tab: end that session first (the bar at the top).',
  'impersonation.reason_required': 'Say why you log in as this person.',
  'impersonation.identity_write': 'While logged in as someone, users, roles and units are not changed: end the Login-as session first.',
  'impersonation.ended': 'The Login-as session has ended: you are yourself again.',
  'user.inactive': 'This person is deactivated.',
  'user.login_taken': 'A user with this login already exists.',
  'user.email_taken': 'Another user already has this e-mail address.',
  'user.deactivate_self': 'You cannot deactivate yourself.',
  'user.deactivate_escalation': 'This person holds identity permissions you do not hold, so you cannot deactivate them: {keys}.',
  'user.reactivate_escalation': 'This person would hold identity permissions you do not hold, so you cannot reactivate them: {keys}.',
  'role.retire_escalation': 'Retiring a role takes it from everyone holding it, so only someone holding all its permissions retires it. You do not hold: {keys}.',
  'identity.last_holder': 'This would leave nobody who can manage roles or give people their roles. Give someone else these permissions first: {keys}.',
  'role.key_taken': 'A role with this key already exists.',
  'role.retired': 'This role is retired.',
  'role.system': 'A system role is never retired.',
  'role.permission_unknown': 'These permissions do not exist: {keys}.',
  'role.permission_escalation': 'You can only give a role, or take from it, permissions you hold yourself. You do not hold: {keys}.',
  'role.no_starting_set': 'The code declares no starting set for this role.',
  'role.not_in_starting_set': 'Not in this role\'s starting set: {keys}. Give it on the Access tab instead.',
  'role.starting_set_nothing': 'The role already has every permission of its starting set.',
  'role.default_escalation': 'A default role is given to every new user, so only someone holding all its permissions makes it default. You do not hold: {keys}.',
  'role.zone_escalation': "Changing where a role counts changes what its holders may do, so it needs every permission of the role. You do not hold: {keys}.",
  'role.zone_unknown': 'This network zone is not configured.',
  'org_unit.self': 'You cannot change your own organization units, nor move or archive a unit you are in; another administrator has to.',
  'org_unit.archived': 'This organization unit is archived.',
  'org_unit_member.held': 'This person is already in this unit.',
  'org_unit_member.revoked': 'This membership has already ended.',
  'org_unit_member.escalation': 'A member holds every role of this unit and of the units above it, so you must hold all their permissions. You do not hold: {keys}.',
  'org_unit_role.held': 'This unit already has this role.',
  'org_unit_role.revoked': 'This role was already removed from the unit.',
  'org_unit_role.escalation': "A unit's role is held by every member, now and later, so you must hold all its permissions. You do not hold: {keys}.",
  'org_unit.move_escalation': 'This move changes what the members below it hold. You do not hold: {keys}.',
  'org_unit.archive_escalation': 'This changes what its members hold. You do not hold: {keys}.',
  'permission.add_and_remove': 'A permission cannot be both added and removed: {keys}.',
  'user_permission.self': 'You cannot change your own permissions; another administrator has to.',
  'user_permission.escalation': "You can only give or take away a person's permissions you hold yourself. You do not hold: {keys}.",
  'user_permission.unknown': 'These permissions do not exist: {keys}.',
  'user_role.held': 'This person already holds this role.',
  'user_role.revoked': 'This grant is already revoked.',
  'user_role.self': 'You cannot grant or revoke your own roles; another administrator has to.',
  'user_role.escalation': 'You can only grant or revoke a role whose permissions you all hold yourself. You do not hold: {keys}.',
  'data_rule.self': 'You hold this role or are in this unit: another administrator changes its data access.',
  'data_rule.key_escalation': 'Changing what this gives needs every permission it gives. You do not hold: {keys}.',
  'data_rule.escalation': 'You see only part of these rows, so you cannot give more: start from one of your own rules (All of: your rule, and more conditions).',
  'data_rule.invalid': 'This condition is not complete: check each line.',
  'data_rule.owner_inactive': 'A retired role or an archived unit is not changed.',
  'data_rule.action_unknown': 'This action has no rows to choose.',
  'data_rule.write_denied': 'You may see this record but not change it.',
  'data_rule.delete_denied': 'You may see this record but not remove it (delete, deactivate or archive).',
  'data_rule.out_of_scope': 'This change would put the record outside what you may change.',
  'user_role.data_escalation': 'This role gives rows you do not see yourself, so you cannot grant it.',
  'org_unit_role.data_escalation': 'This role gives rows you do not see yourself, so you cannot give it to a unit.',
  'org_unit_member.data_escalation': 'This unit gives rows you do not see yourself, so you cannot add people to it.',
  'impersonation.data_escalation': 'This person sees rows you do not see yourself, so you cannot log in as them.',
  'data_rule.preview_escalation': 'This person holds permissions you do not hold, so their preview is not shown: {keys}.',
  'data_rule.reason_required': 'Say why.',
  'org_unit_manager.escalation': "A unit's manager sees rows wherever a rule names the units or people they manage, so only someone who sees all of those rows makes or ends a manager.",
  'org_unit_attribute.escalation': "Rules read this unit's value (\"My unit's …\"), so only someone who sees all of those rows changes it.",
  'org_unit_attribute.invalid': 'This value is not one of the choices (or the text is empty or too long).',
  'org_unit_attribute.unknown': 'This unit attribute does not exist.',
  'data_rule.explain_escalation': 'This person holds permissions you do not hold, so their access is not explained to you: {keys}.',
  'role_access.refused': 'Nothing was saved: the refused changes are marked.',
  'role_access.nothing': 'Nothing changed.',
  'reason.required': 'Say why (a few words).',
  'entity.stale': 'Someone else changed this meanwhile: it was read again; look and change it again.',
}
