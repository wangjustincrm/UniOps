import type { ReactNode } from 'react'
import type { RouteDef } from '@uniops/shell'
import HomePage from '@/pages/HomePage'
import PartnersPage from '@/features/configuration/partners/PartnersPage'
import ConnectionsPage from '@/features/configuration/connections/ConnectionsPage'
import DocumentsPage from '@/features/operations/DocumentsPage'
import LotsPage from '@/features/lots/LotsPage'
import ShippedPage from '@/features/lots/ShippedPage'
import InventoryPage from '@/features/inventory/InventoryPage'
import RunsPage from '@/features/operations/RunsPage'
import AuditLogPage from '@/features/auditLog/AuditLogPage'
import DeliveryPage from '@/features/invoices/DeliveryPage'
import InvoicesPage from '@/features/invoices/InvoicesPage'
import PaymentsPage from '@/features/payments/PaymentsPage'
import SettlementsPage from '@/features/settlements/SettlementsPage'
import TransfersPage from '@/features/transfers/TransfersPage'
import WarehousesPage from '@/features/configuration/warehouses/WarehousesPage'
import CustomerGroupsPage from '@/features/trees/CustomerGroupsPage'
import PlacesPage from '@/features/trees/PlacesPage'
import SalesRollupPage from '@/features/reports/SalesRollupPage'
import CarriersPage from '@/features/configuration/carriers/CarriersPage'
import OrdersPage from '@/features/orders/OrdersPage'
import ItemsPage from '@/features/configuration/items/ItemsPage'
import PartnerCodesPage from '@/features/configuration/partner-codes/PartnerCodesPage'
import DcRoutingPage from '@/features/configuration/dc-routing/DcRoutingPage'
import NotificationRulesPage from '@/features/configuration/notifications/NotificationRulesPage'
import NotificationHistoryPage from '@/features/configuration/notifications/NotificationHistoryPage'
import HealthPage from '@/features/health/HealthPage'
import { recordRoutes } from '@/app/records/recordPages'
import CustomersPage from '@/features/customers/CustomersPage'
import { Permitted } from '@/app/Permitted'
import { CONFIG, OPERATIONS_READ, PARENT as READ, SETTLE } from '@/hooks/usePermissions'

// Who sees what (the user, 2026-12-23): Sales Viewer — Home, Orders, Sales by group, Customers, Transfers, Delivery
// confirmation, Invoices, Inventory, Lots, Shipped; Sales Finance — the same, with Payments and Settlements
// (sales.settle); Sales Operator — the Viewer's pages, with the technical ones (sales.operations.read): Operations, and
// Items, Partner codes and Partner locations read only; System Admin — everything, Configuration too (sales.config).
// The server answers the same: each list's API asks the same key, except where another page reads the list (each
// service says why).

/** A list page: its permission, declared once — the route answers "not permitted" without it (Permitted), and its menu
 *  item (components/layout/AppLayout) is shown only with it. `section`: the menu's heading it is listed under; the
 *  menu lists the pages in this order. */
export interface ModuleRoute extends RouteDef {
  perm: string
  section: string
}

const page = (path: string, element: ReactNode, title: string, icon: string, perm: string, section: string): ModuleRoute => ({
  path, perm, section,
  element: <Permitted perm={perm}>{element}</Permitted>,
  tab: { title, icon, keyStrategy: 'static' },
})

// Module routes, in the menu's order. A record's own route (one tab per record, keyStrategy 'param', as EPMS does;
// user 2026-11-27) is reached from its references, not from the menu: declared once in app/records/recordPages, with
// its own read permission.
export const listRoutes: ModuleRoute[] = [
  page('/home', <HomePage />, 'Home', 'Home', READ, 'Sales'),
  page('/orders', <OrdersPage />, 'Orders', 'ShoppingCart', READ, 'Orders'),
  page('/reports/sales-by-group', <SalesRollupPage />, 'Sales by group', 'ChartColumn', READ, 'Orders'),
  // Personal data (user 2026-12-01): only for whom holds the customers' key.
  page('/customers', <CustomersPage />, 'Customers', 'Users', 'sales.customer.read', 'Orders'),
  page('/deliveries', <DeliveryPage />, 'Delivery confirmation', 'Truck', READ, 'Invoicing'),
  page('/invoices', <InvoicesPage />, 'Invoices', 'Receipt', READ, 'Invoicing'),
  page('/payments', <PaymentsPage />, 'Payments', 'CreditCard', SETTLE, 'Invoicing'),
  page('/settlements', <SettlementsPage />, 'Settlements', 'Landmark', SETTLE, 'Invoicing'),
  page('/transfers', <TransfersPage />, 'Transfers', 'ArrowLeftRight', READ, 'Stock'),
  page('/inventory', <InventoryPage />, 'Inventory', 'Warehouse', READ, 'Stock'),
  page('/lots', <LotsPage />, 'Lots', 'Boxes', READ, 'Stock'),
  page('/shipped', <ShippedPage />, 'Shipped', 'PackageCheck', READ, 'Stock'),
  page('/documents', <DocumentsPage />, 'Documents', 'FileText', OPERATIONS_READ, 'Operations'),
  page('/runs', <RunsPage />, 'Runs and log', 'Activity', OPERATIONS_READ, 'Operations'),
  page('/audit-log', <AuditLogPage />, 'Audit log', 'ScrollText', OPERATIONS_READ, 'Operations'),
  page('/health', <HealthPage />, 'Health', 'HeartPulse', OPERATIONS_READ, 'Operations'),
  page('/notifications', <NotificationHistoryPage />, 'Notification history', 'Mail', OPERATIONS_READ, 'Operations'),
  page('/config/partners', <PartnersPage />, 'Partners', 'Building2', CONFIG, 'Configuration'),
  page('/config/connections', <ConnectionsPage />, 'Connections', 'Plug', CONFIG, 'Configuration'),
  // Read only for the operator (their writes ask sales.config).
  page('/config/items', <ItemsPage />, 'Items', 'Package', OPERATIONS_READ, 'Configuration'),
  page('/config/partner-codes', <PartnerCodesPage />, 'Partner codes', 'Tags', OPERATIONS_READ, 'Configuration'),
  page('/config/dc-routing', <DcRoutingPage />, 'Partner locations', 'Route', OPERATIONS_READ, 'Configuration'),
  page('/config/warehouses', <WarehousesPage />, 'Warehouses', 'Warehouse', CONFIG, 'Configuration'),
  page('/config/customer-groups', <CustomerGroupsPage />, 'Customer groups', 'Network', CONFIG, 'Configuration'),
  page('/config/places', <PlacesPage />, 'Places', 'MapPin', CONFIG, 'Configuration'),
  page('/config/carriers', <CarriersPage />, 'Carriers', 'Truck', CONFIG, 'Configuration'),
  page('/config/notifications', <NotificationRulesPage />, 'Notifications', 'Bell', CONFIG, 'Configuration'),
]

export const moduleRoutes: RouteDef[] = [
  ...listRoutes,
  // A record's own route (one tab per record): from its one declaration (app/records/recordPages).
  ...recordRoutes,
]
