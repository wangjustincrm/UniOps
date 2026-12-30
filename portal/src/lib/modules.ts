/**
 * The UniOps module registry: one entry per module, the single place its name,
 * description and icon are written. Portal Home's module cards and the sign-in
 * page's module list both read it, so a new module (Safety, CMMS …) is added
 * here once and shows up in both.
 *
 * Links, health checks and who may open a module stay where they are decided
 * (PortalHome / navConfig) — this file is words and icons only.
 */
import type { LucideIcon } from 'lucide-react'
import { Briefcase, CalendarClock, Landmark, Network, Receipt, Store, UserCheck, UsersRound, Warehouse } from 'lucide-react'

export type ModuleKey = 'epms' | 'oa' | 'hr' | 'finance' | 'vms' | 'booking' | 'mrp' | 'inventory' | 'sales'

export interface ModuleInfo {
  key: ModuleKey
  label: string
  /** One line for the Portal Home card. */
  description: string
  /** Shorter line for the sign-in page. */
  summary: string
  icon: LucideIcon
}

export const MODULES: readonly ModuleInfo[] = [
  { key: 'epms', label: 'EPMS', icon: Briefcase,
    description: 'Enterprise procurement, purchase orders, goods receipt, invoices',
    summary: 'Requisitions, orders, receipts, invoices' },
  { key: 'oa', label: 'OA', icon: Receipt,
    // Vendor payments left OA (PRD OA §15) — expenses, mileage and travel only.
    description: 'Expense reimbursements, mileage and travel',
    summary: 'Expenses, mileage and travel' },
  // HR (docs/design/HR-MODULE-DESIGN.md): Performance Review first; Staff and
  // Org Chart move in later.
  { key: 'hr', label: 'HR', icon: UsersRound,
    description: 'Performance reviews: probation, semi-annual and annual',
    summary: 'Performance reviews' },
  { key: 'finance', label: 'Finance', icon: Landmark,
    description: 'AP/AR, general ledger, payments, bank rec, budgets, tax',
    summary: 'AP, ledger, payments, bank reconciliation' },
  { key: 'vms', label: 'VMS', icon: UserCheck,
    description: 'Visitor appointments, badge printing, on-site tracking',
    summary: 'Visitors, badges, on-site tracking' },
  { key: 'booking', label: 'Meeting Rooms', icon: CalendarClock,
    description: 'Find and book meeting rooms',
    summary: 'Find and book a room' },
  { key: 'mrp', label: 'MRP', icon: Network,
    description: 'Demand forecast, MPS production planning, BOM explorer',
    summary: 'Forecast, production plan, BOM' },
  { key: 'inventory', label: 'Inventory', icon: Warehouse,
    description: 'WMS and NC stock side by side — reconcile, explain differences, trace batches',
    summary: 'WMS and NC stock side by side' },
  { key: 'sales', label: 'Sales', icon: Store,
    description: 'Customer orders from Shopify, Amazon and EDI partners, through shipment to invoice',
    summary: 'Orders, shipments, invoices' },
]

export const MODULE: Record<ModuleKey, ModuleInfo> =
  Object.fromEntries(MODULES.map((m) => [m.key, m])) as Record<ModuleKey, ModuleInfo>
