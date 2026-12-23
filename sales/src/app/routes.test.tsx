import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import type { ReactElement } from 'react'
import { PermissionProvider } from '@/platform-ui'
import { holds, PARENT } from '@/hooks/usePermissions'
import { listRoutes, moduleRoutes } from './routes'
import { OLD_ADDRESSES } from './oldAddresses'
import { Permitted } from './Permitted'

// Who sees which page (the user, 2026-12-23): each role's keys as identity grants them after 0032_sales_operations_read,
// read as usePermissions does (a child key counts only with sales.read; system_admin passes every key).
const ROLE_KEYS: Record<string, string[]> = {
  viewer: ['sales.read', 'sales.customer.read'],
  finance: ['sales.read', 'sales.customer.read', 'sales.settle'],
  operator: ['sales.read', 'sales.order.operate', 'sales.file.retry', 'sales.transfer.manage', 'sales.inventory.adjust',
    'sales.invoice.manage', 'sales.customer.read', 'sales.order.create', 'sales.transfer.create', 'sales.operations.read'],
}
const canOf = (role: string) => {
  if (role === 'system_admin') return () => true
  const held = (k: string) => ROLE_KEYS[role].includes(k)
  return (k: string) => holds(held)(k) && (k === PARENT || held(PARENT))
}
const menuOf = (role: string) => {
  const can = canOf(role)
  return listRoutes.filter((r) => can(r.perm)).map((r) => `${r.section}: ${r.tab?.title}`)
}

const VIEWER = [
  'Sales: Home', 'Orders: Orders', 'Orders: Sales by group', 'Orders: Customers',
  'Invoicing: Delivery confirmation', 'Invoicing: Invoices',
  'Stock: Transfers', 'Stock: Inventory', 'Stock: Lots', 'Stock: Shipped',
]
const OPERATIONS = ['Operations: Documents', 'Operations: Runs and log', 'Operations: Audit log', 'Operations: Health',
  'Operations: Notification history']
const OPERATOR_CONFIG = ['Configuration: Items', 'Configuration: Partner codes', 'Configuration: Partner locations']

describe('the menu, by role (the routes declare each page\'s key once)', () => {
  it('Sales Viewer: the read pages, nothing technical, no money, no configuration', () => {
    expect(menuOf('viewer')).toEqual(VIEWER)
  })
  it('Sales Finance: the Viewer\'s pages with Payments and Settlements', () => {
    expect(menuOf('finance')).toEqual([...VIEWER.slice(0, 6), 'Invoicing: Payments', 'Invoicing: Settlements', ...VIEWER.slice(6)])
  })
  it('Sales Operator: the Viewer\'s pages, Operations, and Items, Partner codes, Partner locations', () => {
    expect(menuOf('operator')).toEqual([...VIEWER, ...OPERATIONS, ...OPERATOR_CONFIG])
  })
  it('System Admin: every page', () => {
    expect(menuOf('system_admin')).toHaveLength(listRoutes.length)
    expect(menuOf('system_admin')).toEqual(expect.arrayContaining(['Configuration: Partners', 'Configuration: Connections',
      'Configuration: Notifications', 'Invoicing: Payments', ...OPERATIONS]))
  })
  it('no role\'s menu has a heading with one page under it, but the module\'s own (Sales: Home)', () => {
    for (const role of [...Object.keys(ROLE_KEYS), 'system_admin']) {
      const sections = menuOf(role).map((l) => l.split(':')[0])
      const lonely = [...new Set(sections)].filter((s) => s !== 'Sales' && sections.filter((x) => x === s).length === 1)
      expect(lonely, role).toEqual([])
    }
  })
})

describe('every route answers for its own key', () => {
  it('each page route is wrapped in Permitted with the key its menu item has', () => {
    for (const r of listRoutes) {
      const el = r.element as ReactElement<{ perm: string }>
      expect(el.type, r.path).toBe(Permitted)
      expect(el.props.perm, r.path).toBe(r.perm)
    }
  })
  it('a record\'s route too: a settlement is Finance\'s, a customer the customers\' key\'s, an item and a document sales.read', () => {
    const perm = (path: string) => (moduleRoutes.find((r) => r.path === path)!.element as ReactElement<{ perm: string }>).props.perm
    for (const r of moduleRoutes) expect((r.element as ReactElement).type, r.path).toBe(Permitted)
    expect([perm('/settlements/:id'), perm('/customers/:id'), perm('/items/:code'), perm('/documents/:id'), perm('/orders/:id')])
      .toEqual(['sales.settle', 'sales.customer.read', 'sales.read', 'sales.read', 'sales.read'])
  })
  it('an old address goes to a route (so it is gated as any other)', () => {
    const paths = new Set(moduleRoutes.map((r) => r.path))
    for (const { to } of Object.values(OLD_ADDRESSES)) expect(paths.has(to), to).toBe(true)
  })
})

describe('Permitted', () => {
  const at = (can: (k: string) => boolean) => render(
    <PermissionProvider can={can}><Permitted perm="sales.settle"><p>the payments</p></Permitted></PermissionProvider>)
  it('shows the page to whom holds its key', () => {
    at(canOf('finance'))
    expect(screen.getByText('the payments')).toBeInTheDocument()
    expect(screen.queryByText("You don't have access to this page")).toBeNull()
  })
  it('says why to the others, and never draws the page', () => {
    at(canOf('operator'))
    expect(screen.getByText("You don't have access to this page")).toBeInTheDocument()
    expect(screen.queryByText('the payments')).toBeNull()
  })
})
