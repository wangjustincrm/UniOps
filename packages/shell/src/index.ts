export type { TabMeta, TabKind, TabSpec, RouteDef } from './tab/types'
export { resolveRoute, deriveTabMeta } from './tab/routeTable'
export { createTabStore } from './tab/tabStore'
export type { TabStoreState, TabStoreOptions } from './tab/tabStore'
export { TabStoreProvider, useTabStore, useTabStoreApi, useOptionalTabStoreApi } from './tab/TabStoreContext'
export { TabHost } from './tab/TabHost'
export { TabBar } from './tab/TabBar'
export { TabQueryScope, TabRefreshButton, TabStrip, createTabClient, withTabRefresh } from './tab/TabQueryScope'
export { TabRouterSync } from './tab/TabRouterSync'
export { NoRouteMatched } from './tab/RouteRenderer'
export { useTabDirty } from './tab/useTabDirty'
export { useTabSaved } from './tab/TabPane'
export { useReplaceTab } from './tab/useReplaceTab'
export { useBackTab } from './tab/useBackTab'
export { useTabTitle } from './tab/useTabTitle'
export { loadingTitle, docTabTitle, type DocTabTitleState } from './tab/docTitle'
export { TabBackLink } from './tab/TabBackLink'
export type { TabBackLinkProps } from './tab/TabBackLink'
export { RouteRenderer } from './tab/RouteRenderer'

// Assistant overlay. Takes an `ask` function from the host app, so this package
// stays free of any app's API client or auth store.
export { Assistant } from './assistant/Assistant'
export type { AssistantProps } from './assistant/Assistant'
export type {
  AssistantCheck, AssistantContext, AssistantKind, AssistantMessage,
  AssistantPreflight, AssistantReply, AssistantReplyPart, AssistantSavedApi, AssistantSavedList, AssistantSavedQuestion,
  AssistantSources, AssistantTurn,
  AssistantWorkflow, AssistantWorkflowEvent, AssistantWorkflowStep,
} from './assistant/types'

// Shared UI primitives (generic; domain wrappers like StatusBadge stay in apps).
export * from './ui'

// Enter in a one-line field never submits a document form (ISS-0336). Installed
// here, on import, so every module (and every new one) has it.
import { installFormEnterGuard } from './ui/form-keys'
installFormEnterGuard()

// Dates and times (UI-DATE-002): one format, the plant's time zone.
export {
  DEFAULT_TIME_ZONE, setDisplayTimeZone, displayTimeZone, loadDisplayTimeZone,
  zonedParts, toLocalDate, formatDate, formatDateTime, formatTime, timeZoneAbbrev,
  isoDateInZone, todayISO, currentMonthISO, wallClockToISO,
  // ISS-0448: moments, lengths of time, "… ago" and plant calendar day counts.
  formatWhen, formatTimeRange, formatDuration, elapsedMs, formatAgo, formatWeekday,
  plantDaysBetween, plantDaysSince, addDaysISO,
} from './lib/date'

// Role display names (PORTAL.md §4.2), the same in every module's header.
export { ROLE_LABELS, roleLabel } from './lib/roles'

export { errorText, detailText, errorStatus, httpError, noAnswerError, SERVER_TROUBLE_TEXT, CHANGED_BY_OTHERS_TEXT, ASK_ADMIN_TEXT } from './lib/errors'
export { runAction, notifyActionDone, isRefusal } from './tab/actionRefresh'

// Codes and ids as words (ISS-0452): no raw key, no id fragment on screen.
export { humanizeCode, acronymCase, labelOf, docRef, warnMissingLabel } from './lib/labels'

// Approval decisions name the step on screen (ISS-0450): see lib/approval.ts.
export { APPROVAL_DECISIONS, isApprovalDecision, stepOnScreen, type ApprovalDecision, type DocActionBody } from './lib/approval'

export { THEMES, getTheme, getThemeChoice, getSystemTheme, setTheme, setSystemTheme, useTheme, DEFAULT_THEME, THEME_COOKIE, THEME_DEFAULT_COOKIE, type ThemeDef, type ThemeState } from './theme/theme'

// Money on screen (ISS-0307): "CA$1,234.00", "US$…", "€…", "£…", "CN¥…",
// other codes "JPY 1,234.00"; compact "CA$11K" (BUDGET.md BDASH-004a).
export { formatMoney, currencyPrefix, DEFAULT_CURRENCY } from './lib/money'
