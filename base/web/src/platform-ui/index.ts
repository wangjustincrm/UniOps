// The module's UI library (design §13.15). Three layers, one way:
//   primitives/  visual only — imports primitives, lib and @uniops/shell
//   resource/    talking to the API — ResourceClient, querySpec, businessError
//   patterns/    composes primitives and resource — permissions, forms, tables
// Pages and features import from '@/platform-ui' only; this barrel is what they
// use, nothing more. A component a feature needs for the first time is added
// here; tests reach what they need by its direct path.


// ── primitives ───────────────────────────────────────────────────────────────
export { Badge, Button, FormField, Skeleton } from './primitives/shell'
export { Dialog } from './primitives/Dialog'
export { Timeline } from './primitives/Timeline'
export type { TimelineItem } from './primitives/Timeline'
export { CopyChip } from './primitives/Copy'
export { TrackingLink } from './primitives/TrackingLink'
export { Hint, Muted, Text } from './primitives/Text'
export { Icon } from './primitives/Icon'
export { ToastProvider } from './primitives/Toast'
export { Tabs } from './primitives/Tabs'
export { PageHeader } from './primitives/PageHeader'
export { DetailList } from './primitives/DetailList'
export {
  BooleanCell, CountdownCell, DateTimeCell, DateCell, MoneyCell, NumberCell, PlaceCell, RefsCell, RelativeCell, StackedDateTimeCell, StatusCell, TagsCell,
  type RecordRef,
} from './primitives/cells'
export { columnsOf } from './primitives/columns'
export { Checkbox } from './primitives/Checkbox'
export { AlertDialog, AlertDialogAction, AlertDialogCancel } from './primitives/AlertDialog'
export { Collapsible } from './primitives/Collapsible'
export { DateRangeField, type DateRangeValue } from './primitives/DateRangeField'
export { FacetFilter, type Facet } from './primitives/FacetFilter'
export { Kbd } from './primitives/Kbd'
export {
  beforePeriod, dateAndTime, formatShortMoment, formatDateTime, formatDate, formatDuration, formatTime, formatMoney, formatNumber, registerStatusTones, statusTone, timeFromNow,
} from './primitives/format'
export { useNow } from './primitives/useNow'
export { Autocomplete } from './primitives/Autocomplete'
export { MultiChoice } from './primitives/MultiChoice'
export { MultiSelect } from './primitives/MultiSelect'
export { Select, type SelectOption, type SelectProps } from './primitives/Select'
export type { MultiOption } from './primitives/MultiSelect'
export { submitOnEnter } from './primitives/submitOnEnter'
export { DateInput, DateTimeInput, Textarea } from './primitives/FieldInputs'
export { todayDate } from './primitives/dateValues'
export type { ComboOption } from './primitives/Combobox'
export type { ColumnDef } from './primitives/DataTable'
export { startHidden, withHelp } from './primitives/columnMeta'
export { LocalTable } from './primitives/LocalTable'
export { numberColumn, textColumn, readColumn, selectColumn } from './primitives/editableColumns'
export type { EditableColumn } from './primitives/EditableTable'
export { StatCard } from './primitives/StatCard'
export { IconButton } from './primitives/IconButton'
export { Popover } from './primitives/Popover'
export { ChipPopover, type ChipChoice, type ChipPopoverProps } from './primitives/ChipPopover'
export { MatrixGrid, rollUp, type MatrixCell, type MatrixCellContext, type MatrixColumn, type MatrixGridProps, type MatrixRow } from './primitives/MatrixGrid'
export { SidePanel, type SidePanelProps } from './primitives/SidePanel'
export { PathCell } from './primitives/PathCell'
export { PATH_SEP, shortPath } from './primitives/pathParts'
export { TreeView, type TreeKind } from './primitives/TreeView'
export { TreeTable, type TreeColumn, type TreeLine, type TreeTableNode } from './primitives/TreeTable'
export { treeTableRows } from './primitives/treeTableRows'
export { ACTION_ICONS, actionIcon } from './primitives/actionIcons'
export { INNER_ESCAPE, INNER_LAYER, SheetDockContext, SheetLayerContext } from './primitives/sheetLayer'
export { Tooltip } from './primitives/Tooltip'
export { EmptyState } from './primitives/States'
export { PLATFORM_HELP, listTools } from './patterns/listHelp'
export { DisabledReason, HelpProvider, HelpTip, PageHelp, ShowMeAround, TourManager, TourMark, TourScope, useHelp, useTourStop, type HelpCatalog, type HelpEntry, type HelpId, type HelpSource } from './help'
export { ActionBar, AutoGrid, Cluster, Columns, Responsive, Toolbar, type ToolbarItem } from './primitives/Layout'
export { useBreakpoint, useElementWidth, useMediaQuery, type Breakpoint } from './primitives/useResponsive'

// ── resource ─────────────────────────────────────────────────────────────────
export type { QuerySpec, Filter, Page } from './resource/querySpec'
export { useActionSends, useListMeta } from './resource/listMeta'
export type { FieldLevel, FieldLevelName, ListCapabilities, ListMeta } from './resource/listMeta'
export { searchHint, withFieldLevels, withoutHiddenColumns } from './patterns/fieldAccess'
export { createViewsClient } from './resource/viewsApi'
export { requestOpen, requestView, type ViewRequest } from './resource/viewRequests'
export { businessErrorOf, messageFor } from './resource/businessError'
export { createResourceClient } from './resource/ResourceClient'
export { ApiError, createHttpClient, fileNameOf, toApiError, type FullHttpClient, type HttpClientOptions } from './resource/httpClient'
// P1.3: a page signed in through the server (a session cookie, no token): its clients, its state, its screens
export { CSRF_COOKIE, CSRF_HEADER, KIND_HEADER, createSessionClients, createSessionStore, csrfToken, retryUnlessSignedOut, sessionAccess, signInFailedAccess, signInHref, signOut, stateAfter401, useSessionState, type SessionClientOptions, type SessionClients, type SessionState, type SessionStore } from './session/session'
export { createTreeClient, registerTree, treeClientOf, pathText, type TreeClient, type TreeNode, type FoundNode, type PathPart } from './resource/treeClient'
export { queryKeys } from './resource/queryKeys'

// ── patterns ─────────────────────────────────────────────────────────────────
export { PermissionProvider } from './patterns/PermissionGate'
export { useCan, useWhyNot, type Can, type WhyNot } from './patterns/permissions'
export { ActionButton } from './patterns/ActionButton'
export { ConfirmAction } from './patterns/ConfirmAction'
export { AskHost } from './patterns/AskHost'
export { ask, type AskSpec } from './primitives/ask'
export { RowActions } from './patterns/RowActions'
export { RecordActionBar } from './patterns/RecordActionBar'
export { arrange as arrangeActions, MAX_BUTTONS, type BarItem } from './patterns/actionBar'
export { RefLink, ContextMenuAt } from './patterns/RefLink'
export { SensitiveValue, type RevealSource } from './patterns/SensitiveValue'
export { RefCellsProvider, type ColumnRefs } from './patterns/RefCells'
export { copyLink, openInBrowserTab, absoluteHref } from './patterns/links'
export { RecordContainerContext, RecordFromContext, RecordNavContext, ReadOnlyContext, useRecordNav, useRecordTabOpen, type RecordContainer, type RecordFrom, type RecordKey, type RecordNav } from './patterns/recordNav'
export { MasterDetailForm } from './patterns/MasterDetailForm'
export { ADDRESS_FIELDS, CA_PROVINCES, addressSchema, cleanAddress } from './patterns/address'
export { AddressView } from './primitives/AddressView'
export { DiffTable } from './patterns/DiffTable'
export { ChangeBar, type ChangeBarProps, type ChangeLine } from './patterns/ChangeBar'
export { ErrorMessage, ErrorView } from './patterns/ErrorMessage'
export { ListPage, type ListScope } from './patterns/ListPage'
export { TreePage } from './patterns/TreePage'
export { TreePicker } from './patterns/TreePicker'
export type { ListCreate, ListResource } from './patterns/ListPage'
export { ViewsProvider } from './patterns/ViewsProvider'
export { OpenRecordProvider } from './patterns/OpenRecordProvider'
export { DownloadButton } from './patterns/DownloadButton'
export { FileViewer, ViewFileButton, type FileSource } from './patterns/FileViewer'
export { FilePicker } from './primitives/FilePicker'
export { useFileViewer } from './patterns/useFileViewer'
export { saveFile, type FileData } from './lib/files'
export { csvFile, csvText } from './lib/csv'
export { useAction, useAfterAction, type ActionDone, type ActionOptions } from './patterns/useAction'
export { useRecord, useRecordList, useListCount, useLookup, useLookups, recordKey, type ReadOptions } from './patterns/useRecord'
export { QueryState } from './patterns/QueryState'
export { Stack } from './primitives/Layout'
export { FormDialog } from './patterns/FormDialog'
export { AuditLogSheet, EntityChangeDiff, auditWho, type AuditLogDetailShape, type EntityChangeShape } from './patterns/AuditLogSheet'
export { AuditLogPage, createAuditLogClient, type AuditLogClient, type AuditLogRow, type SecurityLogRow } from './patterns/AuditLogPage'
export type { AuditChangeEntry, AuditChangeRow } from './patterns/AuditChanges'
export { AUDIT_HELP } from './patterns/auditHelp'
export { defineActions, type RecordAction, type ActionPlacement, type ActionInput, type ActionHost } from './patterns/recordActions'
export { RowActionMenu } from './patterns/RecordActions'
export { useRecordActionItems } from './patterns/recordActionItems'
export { RecordActionDialog, type ActionTarget } from './patterns/RecordActionDialog'
export type { ActionOut, ActionResultRow, ActionRunBody, Allowance, RecordAllowed } from './resource/ResourceClient'
export { ActionRefused, actionDone, problemDone, runOne } from './resource/runOne'
export { ActionErrors } from './patterns/actionErrors'
export { useGoTo, useOpenRecord, useOpenView } from './patterns/openRecord'
export { SchemaForm } from './patterns/SchemaForm'
export type { FieldSpec } from './patterns/SchemaForm'
export { CrudPage, CrudRecord, CrudEditForm, type CrudPageProps } from './patterns/CrudPage'
export { useRefresh, compareRecord, compareRows } from './patterns/useRefresh'
export { RecordHistory } from './patterns/RecordHistory'
export { versionOf } from './patterns/editVersion'
export { useNotices } from './patterns/notices'
export type { NoticeInput } from './patterns/notices'
export { NoticeScope } from './patterns/TableStatusBar'
export { Callout } from './primitives/Callout'
export { RecordSheet, RecordSheetHostContext, FormSheet } from './patterns/RecordSheet'
export { Section } from './patterns/Section'
export type { RecordFact, RecordMenuItem, RecordTab } from './patterns/RecordSheet'
export { PAGE_ACTIVITY_OPTIONS, PageActivityContext, usePageActive, type PageActivity } from './patterns/pageActivity'
export { allowLinkHosts, fillTemplate, isAllowedHref, templateFields, type LinkTemplate, type RowTemplate, type TemplateFields } from './primitives/linkTemplate'

// ── identity (the base's Users / Roles screens, for any module: mounted with its own HttpClient). Only the pages are
// exported: their tabs (a person's roles, a role's permissions) are inside them and may be redesigned freely. ─────
export {
  IDENTITY_ERRORS, IMPERSONATION_HEADER, IMPERSONATION_MINE_KEY, createIdentityClient, whyNotFromMe,
  type GrantRow, type ImpersonationMine, type ImpersonationRead, type ImpersonationStarted, type Impersonator, type IdentityClient, type InheritedRole, type OrgUnitMemberGrant, type OrgUnitMembers, type OrgUnitRoleGrant,
  type OrgUnitRoles, type UserOrgUnits, type IdentityHttp, type IdentityMe, type KeySource, type PermissionChanges,
  type PermissionGrant, type PermissionGroup, type PermissionNode, type RequestNetwork, type UserKey, type UserPermissions,
  type RoleCreate, type RolePermissions, type RoleRead, type RoleUpdate, type UserCreate, type UserRead, type UserRoleGrant,
  type UserRoles, type SignInAccount, type SignInAccounts, type LiveSignInSession, type SignInSessions, type UserUpdate, type CellMode, type DataCellRead, type DataCells, type DataPreview,
  type DataRuleBlock, type DataRuleOwner, type DataRuleType, type RuleAtom, type RuleFieldInfo, type RuleNode,
  type AccessEntity, type AccessKeyCell, type AccessLock, type AccessModule, type AccessMoreKey, type AccessOwner, type AccessRead,
  type AccessRefusal, type AccessScope, type AccessSource, type Holder, type RoleAccessChange, type ScopeChange, type Verb,
  type DataExplanation, type ExplainBlock, type ExplainSource, type UnitAttributeType, type UnitAttributeValueRead, type UnitAttributes,
} from './identity/client'
export { UsersPage } from './identity/UsersPage'
export { RolesPage } from './identity/RolesPage'
export { OrgUnitsPage } from './identity/OrgUnitsPage'
export { ExplainDialog } from './identity/ExplainDialog'
export { ImpersonationBanner } from './identity/ImpersonationBanner'

// ── shell (the app's frame: menu, tabs, header, providers) ───────────────────
export { AppShell, ShellNavContext, ShellRoutesContext, useShellNav, useShellRoutes, type AppShellProps, type ShellAccess, type ShellUser, type ShellUserAction } from './shell/AppShell'
export { gatePages, navOf, routesOf, type NavEntry, type ShellPage } from './shell/pages'
export { NavCards } from './shell/NavCards'
export { NotFoundPage, useRecordRoute, type RecordAddress } from './patterns/recordRoute'
export { AppTabBar } from './shell/AppTabBar'
export { useRecordTabCap, useTabActions, recordTabTest, type TabActions } from './shell/tabActions'
export { RECORD_TAB_CAPS, RECORD_TAB_CAP_DEFAULT, tabSession, useTabSession, type ClosedTab, type TabNotice } from './shell/tabSession'
export { TabActivity } from './shell/TabActivity'
export { withTabActivity } from './shell/tabRoutes'
export { tabIcon } from './shell/tabIcon'
export { failed, refetchFailed, refetchOnWindowFocus, useRecoverFailedQueries } from './shell/recoverFailedQueries'
