/**
 * navConfig — the SINGLE source of truth for the Portal sidebar.
 *
 * Both the Home screen (PortalHome) and every chrome-wrapped page
 * (PortalChromeLayout) render their sidebar from PORTAL_NAV_SECTIONS via the
 * shared <PortalSidebar>. Keeping one array here prevents the two sidebars from
 * drifting apart (the bug where Finance items differed between Home and the
 * budget/finance pages).
 *
 * Finance visibility is gated by the current user's effective permissions
 * (primary ∪ additional roles, served by GET /config/me/permissions), not
 * hardcoded role lists — see `permission` below and useRolePermissions().
 */
import {
  Home, ShoppingCart, Wallet, UserCheck, Settings, Database, Landmark, CalendarClock, ShieldCheck, GitBranch,
  Network, Repeat, Warehouse, Layers, IdCard, Users, Building2, UsersRound,
  Store,
} from 'lucide-react'

// MRP has no single landing tile like the other modules — Portal links
// directly into three of its routes (Task 8 scaffold: Forecast, Consignment
// Stock, BOM Explorer), each permission-gated on its own. Taken from lib/api
// (rather than via HrefContext, whose oa/vms/etc. fields are populated by
// PortalSidebar/PortalPageLayout/PortalHome) and re-exported here so existing
// importers keep working; lib/api is where every module origin now lives, so
// the returnUrl allow-list sees this one too.
import { MRP_URL, INVENTORY_URL, SALES_URL, HR_URL } from '@/lib/api'
export { MRP_URL }

export interface NavItemDef {
  label: string
  icon: React.ComponentType<{ className?: string }>
  /**
   * One of:
   *  - 'portal:/path' → local Portal route
   *  - 'epms' / 'oa' / 'vms' → module landing (resolved with session handoff)
   *  - 'epms:/sub' → EPMS sub-route with session handoff
   *  - 'admin' → portal /admin route
   */
  href: string
  /** Permission key. Visible when perms[key] is true. */
  permission?: string
  /** Visible when the user has ANY of these permissions (e.g. a module
   *  whose pages span several permission keys). */
  anyPermission?: string[]
  /** Visible only to system_admin (used for portal-admin pages without a permission key). */
  adminOnly?: boolean
}

/** Permissions that grant access to the Finance module (finance + budget pages). */
export const FINANCE_ACCESS_PERMS = ['view_finance', 'view_budget_dashboard', 'view_budget_plans', 'finance.analysis.view']

/** Permissions that grant access to the Booking module. */
export const BOOKING_ACCESS_PERMS = ['view_booking', 'manage_meeting_rooms']

/** Permissions that grant access to the Sales module — any one of its keys
 *  (design 2026-10-23-order-bridge-design.md §6; sales.settle, Finance's, 2026-11-23);
 *  the module gates each page by its own key. */
export const SALES_ACCESS_PERMS = [
  'sales.read', 'sales.order.operate', 'sales.file.retry', 'sales.transfer.manage',
  'sales.inventory.adjust', 'sales.invoice.manage', 'sales.config', 'sales.settle',
]

export interface NavSectionDef {
  title?: string
  /** Render as one expandable sidebar entry (label = title) instead of a
   *  heading with the items always listed. Opens by itself when the current
   *  page is one of its items. */
  collapsible?: { icon: React.ComponentType<{ className?: string }> }
  items: NavItemDef[]
}

export const PORTAL_NAV_SECTIONS: NavSectionDef[] = [
  {
    items: [
      { label: 'Home', icon: Home, href: 'portal:/' },
    ],
  },
  {
    // Applications, not pages. Each entry opens a module at its own root and
    // that module's own sidebar takes over from there. Do not add a deep link
    // to a single screen here — Agreements was listed for a while and it made
    // one EPMS page look like a sibling of EPMS itself, reachable from Portal
    // while every other EPMS page was not. It lives in the EPMS sidebar
    // (epms/src/components/layout/Sidebar.tsx), gated on the same permission.
    title: 'MODULES',
    items: [
      { label: 'Procurement', icon: ShoppingCart, href: 'epms' },
      { label: 'OA',          icon: Wallet,       href: 'oa' },
      // HR: everyone signed in has their own reviews (and those they write),
      // so it is ungated like OA; HR's own pages are gated inside the module.
      { label: 'HR',          icon: UsersRound,   href: 'hr' },
      { label: 'VMS',         icon: UserCheck,    href: 'vms' },
      { label: 'Finance',     icon: Landmark,     href: 'finance', anyPermission: FINANCE_ACCESS_PERMS },
      { label: 'Meeting Rooms', icon: CalendarClock, href: 'booking', anyPermission: BOOKING_ACCESS_PERMS },
      // MRP is a single module entry like its siblings — its own sidebar owns
      // the page-level navigation (Forecast / Consignment Stock / BOM Explorer).
      // Gated on mrp.report.view, not mrp.demand.write: every read the MRP
      // pages perform on load requires mrp.report.view, and packages/authz has
      // no write⇒read implication — a planner granted only mrp.demand.write
      // (as the nav previously advertised) would see the entry appear, then
      // have every fetch 403 forever (I5, final-phase review). mrp.demand.write
      // is still required for the in-page write actions.
      { label: 'MRP',         icon: Network,      href: 'mrp', permission: 'mrp.report.view' },
      // Inventory: WMS and NC stock side by side. Every page reads under
      // inventory.view; cost columns and Settings writes have their own keys
      // and are gated inside the module.
      { label: 'Inventory',   icon: Warehouse,    href: 'inventory', permission: 'inventory.view' },
      { label: 'Sales',       icon: Store,        href: 'sales', anyPermission: SALES_ACCESS_PERMS },
    ],
  },
  {
    // Master data, gathered in one place. Users and Departments moved here
    // from the Admin Panel; Staff (employee master, docs/prd/EMPLOYEES.md) and
    // the other MDM pages follow as they are built or moved.
    title: 'MDM',
    collapsible: { icon: Layers },
    items: [
      { label: 'Staff',       icon: IdCard,    href: 'portal:/mdm/staff',       permission: 'employee.view' },
      { label: 'Org Chart',   icon: Network,   href: 'portal:/mdm/org-chart',   permission: 'employee.view' },
      { label: 'Users',       icon: Users,     href: 'portal:/mdm/users',       adminOnly: true },
      { label: 'Departments', icon: Building2, href: 'portal:/mdm/departments', adminOnly: true },
    ],
  },
  {
    title: 'ADMIN',
    items: [
      { label: 'Admin',            icon: Settings,    href: 'admin',                          adminOnly: true },
      { label: 'Data Maintenance', icon: Database,    href: 'portal:/admin/data-maintenance', permission: 'data_maintenance' },
      { label: 'Access Control',   icon: ShieldCheck, href: 'portal:/admin/access-control',   adminOnly: true },
      { label: 'Approval Routing', icon: GitBranch,   href: 'portal:/admin/approval-routing', adminOnly: true },
      { label: 'Approval Delegation', icon: Repeat,   href: 'portal:/admin/approval-delegation', adminOnly: true },
    ],
  },
]

/** Whether a nav item is visible for the given role + flat permissions map. */
export function isNavItemVisible(
  item: NavItemDef,
  userRole: string | null,
  perms: Record<string, boolean> | undefined,
): boolean {
  // system_admin sees everything.
  if (userRole === 'system_admin') return true
  if (item.adminOnly) return false
  if (item.anyPermission) {
    return item.anyPermission.some((p) => !!perms?.[p])
  }
  if (item.permission) {
    return !!perms?.[item.permission]
  }
  return true
}

/** The ADMIN entries that are pages of their own, not the Admin Panel itself
 *  (Access Control, Approval Routing, Approval Delegation, Data Maintenance).
 *
 *  The Admin Panel at /admin draws its own sidebar, and an admin who goes
 *  "Portal → Admin" — as the PRD words it — lands there and never sees this
 *  sidebar again, so the three approval/access pages read as missing from
 *  production (ISS-0027). The panel lists these as links. They are read from
 *  the ADMIN section above, under the same visibility rule, so the two menus
 *  cannot drift apart. */
export function adminPageLinks(
  userRole: string | null,
  perms: Record<string, boolean> | undefined,
): NavItemDef[] {
  // MDM pages are listed too: Users and Departments used to be panel sections,
  // and an admin inside the panel must still find them (same reason as above).
  return PORTAL_NAV_SECTIONS
    .filter((s) => s.title === 'MDM' || s.title === 'ADMIN')
    .flatMap((s) => s.items)
    .filter((item) =>
      (item.href.startsWith('portal:/mdm/') || item.href.startsWith('portal:/admin/'))
      && isNavItemVisible(item, userRole, perms))
}

export interface HrefContext {
  epmsHref: string
  oaHref: string
  vmsHref: string
  financeHref: string
  bookingHref: string
  /** base64 session for epms:/… sub-route handoff. */
  session: string
  epmsUrl: string
}

/** Resolve a nav item href key into a real URL. */
export function resolveNavHref(key: string, ctx: HrefContext): string {
  if (key === 'epms') return ctx.epmsHref
  if (key === 'oa')   return ctx.oaHref
  if (key === 'vms')  return ctx.vmsHref
  if (key === 'finance') return ctx.financeHref
  if (key === 'booking') return ctx.bookingHref
  // Bare 'mrp' lands on the module root, which redirects to its default page —
  // same shape as the sibling module entries above. The session fragment is
  // still needed because MRP is a separate origin.
  if (key === 'mrp') return ctx.session ? `${MRP_URL}/#__session=${ctx.session}` : MRP_URL
  if (key === 'inventory') return ctx.session ? `${INVENTORY_URL}/#__session=${ctx.session}` : INVENTORY_URL
  if (key === 'sales') return ctx.session ? `${SALES_URL}/#__session=${ctx.session}` : SALES_URL
  if (key === 'hr') return ctx.session ? `${HR_URL}/#__session=${ctx.session}` : HR_URL
  if (key === 'admin') return '/admin'
  if (key.startsWith('portal:')) return key.slice('portal:'.length)
  if (key.startsWith('epms:')) {
    const path = key.slice('epms:'.length)
    return ctx.session ? `${ctx.epmsUrl}${path}#__session=${ctx.session}` : `${ctx.epmsUrl}${path}`
  }
  if (key.startsWith('mrp:')) {
    const path = key.slice('mrp:'.length)
    return ctx.session ? `${MRP_URL}${path}#__session=${ctx.session}` : `${MRP_URL}${path}`
  }
  return '#'
}
