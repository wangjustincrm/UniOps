import { loadingTitle, type RouteDef } from '@uniops/shell'
import DashboardRouter from '@/pages/dashboard/DashboardRouter'
import TaskInboxPage from '@/pages/tasks/TaskInboxPage'
import PrListPage from '@/pages/pr/PrListPage'
import PrCreatePage from '@/pages/pr/PrCreatePage'
import PrDetailPage from '@/pages/pr/PrDetailPage'
import PrEditPage from '@/pages/pr/PrEditPage'
import PoListPage from '@/pages/po/PoListPage'
import PoCreatePage from '@/pages/po/PoCreatePage'
import PoDetailPage from '@/pages/po/PoDetailPage'
import PoEditPage from '@/pages/po/PoEditPage'
import PoImportedEditPage from '@/pages/po/PoImportedEditPage'
import GrListPage from '@/pages/gr/GrListPage'
import GrCreatePage from '@/pages/gr/GrCreatePage'
import ReceivingReportPage from '@/pages/gr/ReceivingReportPage'
import GrDetailPage from '@/pages/gr/GrDetailPage'
import CollectionConfirmPage from '@/pages/gr/CollectionConfirmPage'
import ServiceGrConfirmPage from '@/pages/gr/ServiceGrConfirmPage'
import InvoiceListPage from '@/pages/invoices/InvoiceListPage'
import InvoiceDetailPage from '@/pages/invoices/InvoiceDetailPage'
import AgreementListPage from '@/pages/agreements/AgreementListPage'
import AgreementCreatePage from '@/pages/agreements/AgreementCreatePage'
import AgreementEditPage from '@/pages/agreements/AgreementEditPage'
import AgreementDetailPage from '@/pages/agreements/AgreementDetailPage'
import ReceiptListPage from '@/pages/receipts/ReceiptListPage'
import ReceiptCreatePage from '@/pages/receipts/ReceiptCreatePage'
import ReceiptDetailPage from '@/pages/receipts/ReceiptDetailPage'
import PaListPage from '@/pages/pa/PaListPage'
import PaCreatePage from '@/pages/pa/PaCreatePage'
import PaDetailPage from '@/pages/pa/PaDetailPage'
import PaEditPage from '@/pages/pa/PaEditPage'
import BudgetDashboard from '@/pages/budget/BudgetDashboard'
import BudgetCatalogPage from '@/pages/budget/BudgetCatalogPage'
import BudgetPlanListPage from '@/pages/budget/BudgetPlanListPage'
import BudgetPlanEditPage from '@/pages/budget/BudgetPlanEditPage'
import ReportCentrePage from '@/pages/reports/ReportCentrePage'
import VendorsPage from '@/pages/vendors/VendorsPage'
import ProjectsPage from '@/pages/projects/ProjectsPage'
import PartsListPage from '@/pages/parts/PartsListPage'
import ProfilePage from '@/pages/profile/ProfilePage'
import AdminPanel from '@/pages/admin/AdminPanel'
import { VendorCreditsPage } from '@/pages/vendorcredits/VendorCreditsPage'
import FreightPage from '@/pages/freight/FreightPage'
import FreightInvoiceRedirect from '@/pages/freight/FreightInvoiceRedirect'
import ShipmentDetailPage from '@/pages/freight/ShipmentDetailPage'

// An id-keyed tab shows the document kind until the page knows its number
// (docTabTitle); a route title never contains the id (ISS-0452).

export const epmsRoutes: RouteDef[] = [
  { path: '/dashboard', element: <DashboardRouter />, tab: { title: 'Dashboard', icon: 'LayoutDashboard', keyStrategy: 'static', pinned: true } },
  { path: '/tasks', element: <TaskInboxPage />, tab: { title: 'Task Inbox', icon: 'CheckSquare', keyStrategy: 'static' } },

  { path: '/pr', element: <PrListPage />, tab: { title: 'Purchase Requisitions', icon: 'ClipboardList', keyStrategy: 'static' } },
  { path: '/pr/new', element: <PrCreatePage />, tab: { title: 'New PR', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true, reloadOnQuery: true } },
  { path: '/pr/:id/edit', element: <PrEditPage />, tab: { title: loadingTitle('Edit PR'), icon: 'ClipboardList', keyStrategy: 'param', paramName: 'id', guardUnsaved: true } },
  { path: '/pr/:id', element: <PrDetailPage />, tab: { title: loadingTitle('PR'), icon: 'ClipboardList', keyStrategy: 'param', paramName: 'id' } },

  { path: '/po', element: <PoListPage />, tab: { title: 'Purchase Orders', icon: 'Package', keyStrategy: 'static' } },
  { path: '/po/new', element: <PoCreatePage />, tab: { title: 'New PO', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true, reloadOnQuery: true } },
  { path: '/po/:id/edit', element: <PoEditPage />, tab: { title: loadingTitle('Edit PO'), icon: 'Package', keyStrategy: 'param', paramName: 'id', guardUnsaved: true } },
  { path: '/po/:id/edit-imported', element: <PoImportedEditPage />, tab: { title: loadingTitle('Edit Details'), icon: 'Package', keyStrategy: 'param', paramName: 'id', guardUnsaved: true } },
  { path: '/po/:id', element: <PoDetailPage />, tab: { title: loadingTitle('PO'), icon: 'Package', keyStrategy: 'param', paramName: 'id' } },

  { path: '/gr', element: <GrListPage />, tab: { title: 'Goods Receipt', icon: 'Warehouse', keyStrategy: 'static' } },
  { path: '/gr/new', element: <GrCreatePage />, tab: { title: 'New GR', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true, reloadOnQuery: true } },
  // Literal, so it must sit above /gr/:id — that route would otherwise claim
  // 'report' as a document id.
  { path: '/gr/report', element: <ReceivingReportPage />, tab: { title: 'Receiving Report', icon: 'ClipboardList', keyStrategy: 'static' } },
  { path: '/gr/:id/collect', element: <CollectionConfirmPage />, tab: { title: loadingTitle('Collect'), icon: 'Warehouse', keyStrategy: 'param', paramName: 'id' } },
  { path: '/gr/:id/service-confirm', element: <ServiceGrConfirmPage />, tab: { title: loadingTitle('Confirm'), icon: 'Warehouse', keyStrategy: 'param', paramName: 'id' } },
  { path: '/gr/:id', element: <GrDetailPage />, tab: { title: loadingTitle('GR'), icon: 'Warehouse', keyStrategy: 'param', paramName: 'id' } },

  { path: '/invoices', element: <InvoiceListPage />, tab: { title: 'Invoices', icon: 'FileText', keyStrategy: 'static' } },
  { path: '/invoices/:id', element: <InvoiceDetailPage />, tab: { title: loadingTitle('Invoice'), icon: 'FileText', keyStrategy: 'param', paramName: 'id' } },

  { path: '/vendor-credits', element: <VendorCreditsPage />, tab: { title: 'Vendor Credits', icon: 'FileText', keyStrategy: 'static' } },
  { path: '/agreements', element: <AgreementListPage />, tab: { title: 'Agreements', icon: 'FileSignature', keyStrategy: 'static' } },
  { path: '/agreements/new', element: <AgreementCreatePage />, tab: { title: 'New Agreement', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true } },
  { path: '/agreements/:id/edit', element: <AgreementEditPage />, tab: { title: loadingTitle('Edit Agreement'), icon: 'FileSignature', keyStrategy: 'param', paramName: 'id', guardUnsaved: true } },
  { path: '/agreements/:id', element: <AgreementDetailPage />, tab: { title: loadingTitle('Agreement'), icon: 'FileSignature', keyStrategy: 'param', paramName: 'id' } },

  { path: '/receipts', element: <ReceiptListPage />, tab: { title: 'Agreement Receipts', icon: 'Receipt', keyStrategy: 'static' } },
  { path: '/receipts/new', element: <ReceiptCreatePage />, tab: { title: 'New Receipt', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true, reloadOnQuery: true } },
  // After /receipts/new, matching how /gr/:id and /agreements/:id sit below
  // their own literal sub-paths in this table.
  { path: '/receipts/:id', element: <ReceiptDetailPage />, tab: { title: loadingTitle('Receipt'), icon: 'Receipt', keyStrategy: 'param', paramName: 'id' } },

  { path: '/pa', element: <PaListPage />, tab: { title: 'Payment Applications', icon: 'CreditCard', keyStrategy: 'static' } },
  { path: '/pa/new', element: <PaCreatePage />, tab: { title: 'New PA', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true, reloadOnQuery: true } },
  { path: '/pa/create', element: <PaCreatePage />, tab: { title: 'New PA', icon: 'Plus', keyStrategy: 'static', guardUnsaved: true, reloadOnQuery: true } },
  { path: '/pa/:id/edit', element: <PaEditPage />, tab: { title: loadingTitle('Edit PA'), icon: 'CreditCard', keyStrategy: 'param', paramName: 'id', guardUnsaved: true } },
  { path: '/pa/:id', element: <PaDetailPage />, tab: { title: loadingTitle('PA'), icon: 'CreditCard', keyStrategy: 'param', paramName: 'id' } },

  // ?tab= picks Shipments / Invoices / Create PA inside the one static tab;
  // links from other tabs re-point it first (pages/freight/useFreightNav.ts).
  { path: '/freight', element: <FreightPage />, tab: { title: 'Freight', icon: 'Truck', keyStrategy: 'static' } },
  { path: '/freight/invoices/:id', element: <FreightInvoiceRedirect />, tab: { title: loadingTitle('Freight Invoice'), icon: 'Truck', keyStrategy: 'param', paramName: 'id' } },
  { path: '/freight/shipments/:id', element: <ShipmentDetailPage />, tab: { title: loadingTitle('Shipment'), icon: 'Truck', keyStrategy: 'param', paramName: 'id' } },

  { path: '/budget', element: <BudgetDashboard />, tab: { title: 'Budget Dashboard', icon: 'PiggyBank', keyStrategy: 'static' } },
  { path: '/budget/catalog', element: <BudgetCatalogPage />, tab: { title: 'Account Catalog', icon: 'FolderTree', keyStrategy: 'static' } },
  { path: '/budget/plans', element: <BudgetPlanListPage />, tab: { title: 'Budget Plans', icon: 'ClipboardList', keyStrategy: 'static' } },
  { path: '/budget/plans/:id', element: <BudgetPlanEditPage />, tab: { title: loadingTitle('Plan'), icon: 'ClipboardList', keyStrategy: 'param', paramName: 'id' } },
  { path: '/reports', element: <ReportCentrePage />, tab: { title: 'Reports', icon: 'FolderOpen', keyStrategy: 'static' } },

  { path: '/vendors', element: <VendorsPage />, tab: { title: 'Vendors', icon: 'Building2', keyStrategy: 'static' } },
  { path: '/projects', element: <ProjectsPage />, tab: { title: 'Projects', icon: 'FolderTree', keyStrategy: 'static' } },
  { path: '/parts', element: <PartsListPage />, tab: { title: 'Parts Catalog', icon: 'Wrench', keyStrategy: 'static' } },

  { path: '/profile', element: <ProfilePage />, tab: { title: 'My Profile', icon: 'User', keyStrategy: 'static' } },
  { path: '/admin', element: <AdminPanel />, tab: { title: 'Admin Panel', icon: 'Settings', keyStrategy: 'static' } },
]
