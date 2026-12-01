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
import OrderRecordPage from '@/app/records/OrderRecordPage'
import ItemRecordPage from '@/app/records/ItemRecordPage'
import LotRecordPage from '@/app/records/LotRecordPage'

// Module routes. Every list route also appears in NAV (components/layout/AppLayout)
// with the permission key that gates it. A record's own route (one tab per record, keyStrategy 'param', as EPMS
// does; user 2026-11-27) is reached from its references, not from the menu: app/records.
export const moduleRoutes: RouteDef[] = [
  {
    path: '/home',
    element: <HomePage />,
    tab: { title: 'Home', icon: 'Home', keyStrategy: 'static' },
  },
  {
    path: '/config/partners',
    element: <PartnersPage />,
    tab: { title: 'Partners', icon: 'Building2', keyStrategy: 'static' },
  },
  {
    path: '/config/connections',
    element: <ConnectionsPage />,
    tab: { title: 'Connections', icon: 'Plug', keyStrategy: 'static' },
  },
  {
    path: '/documents',
    element: <DocumentsPage />,
    tab: { title: 'Documents', icon: 'FileText', keyStrategy: 'static' },
  },
  { path: '/orders', element: <OrdersPage />, tab: { title: 'Orders', icon: 'ShoppingCart', keyStrategy: 'static' } },
  { path: '/reports/sales-by-group', element: <SalesRollupPage />, tab: { title: 'Sales by group', icon: 'ChartColumn', keyStrategy: 'static' } },
  { path: '/config/items', element: <ItemsPage />, tab: { title: 'Items', icon: 'Package', keyStrategy: 'static' } },
  { path: '/config/partner-codes', element: <PartnerCodesPage />, tab: { title: 'Partner codes', icon: 'Tags', keyStrategy: 'static' } },
  { path: '/config/dc-routing', element: <DcRoutingPage />, tab: { title: 'DC routing', icon: 'Route', keyStrategy: 'static' } },
  {
    path: '/runs',
    element: <RunsPage />,
    tab: { title: 'Runs and log', icon: 'Activity', keyStrategy: 'static' },
  },
  { path: '/audit-log', element: <AuditLogPage />, tab: { title: 'Audit log', icon: 'ScrollText', keyStrategy: 'static' } },
  { path: '/lots', element: <LotsPage />, tab: { title: 'Lots', icon: 'Boxes', keyStrategy: 'static' } },
  { path: '/shipped', element: <ShippedPage />, tab: { title: 'Shipped', icon: 'PackageCheck', keyStrategy: 'static' } },
  { path: '/inventory', element: <InventoryPage />, tab: { title: 'Inventory', icon: 'Warehouse', keyStrategy: 'static' } },
  { path: '/deliveries', element: <DeliveryPage />, tab: { title: 'Delivery confirmation', icon: 'Truck', keyStrategy: 'static' } },
  { path: '/invoices', element: <InvoicesPage />, tab: { title: 'Invoices', icon: 'Receipt', keyStrategy: 'static' } },
  { path: '/payments', element: <PaymentsPage />, tab: { title: 'Payments', icon: 'CreditCard', keyStrategy: 'static' } },
  { path: '/settlements', element: <SettlementsPage />, tab: { title: 'Settlements', icon: 'Landmark', keyStrategy: 'static' } },
  { path: '/transfers', element: <TransfersPage />, tab: { title: 'Transfers', icon: 'ArrowLeftRight', keyStrategy: 'static' } },
  { path: '/config/warehouses', element: <WarehousesPage />, tab: { title: 'Warehouses', icon: 'Warehouse', keyStrategy: 'static' } },
  { path: '/config/customer-groups', element: <CustomerGroupsPage />, tab: { title: 'Customer groups', icon: 'Network', keyStrategy: 'static' } },
  { path: '/config/places', element: <PlacesPage />, tab: { title: 'Places', icon: 'MapPin', keyStrategy: 'static' } },
  { path: '/config/carriers', element: <CarriersPage />, tab: { title: 'Carriers', icon: 'Truck', keyStrategy: 'static' } },
  { path: '/health', element: <HealthPage />, tab: { title: 'Health', icon: 'HeartPulse', keyStrategy: 'static' } },
  { path: '/orders/:id', element: <OrderRecordPage />, tab: { title: (p) => `Order #${p.id}`, icon: 'ShoppingCart', keyStrategy: 'param', paramName: 'id' } },
  { path: '/items/:code', element: <ItemRecordPage />, tab: { title: (p) => p.code, icon: 'Package', keyStrategy: 'param', paramName: 'code' } },
  { path: '/lots/:lot', element: <LotRecordPage />, tab: { title: (p) => `Lot ${p.lot}`, icon: 'Boxes', keyStrategy: 'param', paramName: 'lot' } },
  { path: '/notifications', element: <NotificationHistoryPage />, tab: { title: 'Notification history', icon: 'Mail', keyStrategy: 'static' } },
  { path: '/config/notifications', element: <NotificationRulesPage />, tab: { title: 'Notifications', icon: 'Bell', keyStrategy: 'static' } },
]
