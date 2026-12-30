// Current user's effective permissions — served by identity, proxied through
// epms-api's GET /config/me/permissions (same endpoint mrp/finance/epms use).
//
// That endpoint returns the role-union matrix WITHOUT the system_admin
// short-circuit that the backend gates apply (packages/authz has_permission:
// "system_admin short-circuits"). A system_admin whose matrix row lacks a key
// would otherwise see a page hidden that sales-api would happily serve,
// so `can()` applies the same rule here.
import { useQuery } from '@tanstack/react-query'
import { epmsApi, hasSession } from '@/lib/api'
import { useModuleAuth } from '@/store/auth'

export interface MyPermissions {
  permissions: Record<string, boolean>
  roles: string[]
}

// The module's permission keys. Every key but sales.read is its child: it counts only with sales.read (sales-api
// app/core/permissions.py, enforced by its check_permission), so the module is reachable with sales.read; each nav
// item is gated by its own key (design §7, the Finance pattern).
export const MODULE_PERMS = ['sales.read', 'sales.order.operate', 'sales.file.retry', 'sales.transfer.manage', 'sales.inventory.adjust', 'sales.invoice.manage', 'sales.config', 'sales.settle',
  'sales.order.create', 'sales.transfer.create', 'sales.operations.read'] as const

/** The parent of every other Sales key. */
export const PARENT = 'sales.read'
/** The technical pages, read only (user 2026-12-23; identity 0032_sales_operations_read: Sales Operator's). */
export const OPERATIONS_READ = 'sales.operations.read'
/** Finance's: Payments and Settlements (user 2026-12-23), Mark settled. */
export const SETTLE = 'sales.settle'
/** Configuration: System Admin's. */
export const CONFIG = 'sales.config'

/** The Sales Clerk's keys (user 2026-12-14) and the operator's keys that include them: whoever holds the broad key holds
 *  the narrow one too, granted or not — the server's `included_in` (sales-api app/core/permissions.py). A button for
 *  the clerk's work asks for the narrow key alone. */
export const INCLUDED_IN: Readonly<Record<string, readonly string[]>> = {
  'sales.order.create': ['sales.order.operate'],
  'sales.transfer.create': ['sales.transfer.manage'],
}

/** Whether a key is held: granted, or through a broader key that includes it (INCLUDED_IN). The parent rule is apart. */
export const holds = (held: (key: string) => boolean) => (key: string): boolean => held(key) || (INCLUDED_IN[key] ?? []).some(held)

export function usePermissions() {
  const role = useModuleAuth((s) => s.user?.role ?? null)
  const query = useQuery<MyPermissions>({
    queryKey: ['my-permissions'],
    queryFn: () => epmsApi.get<MyPermissions>('/api/v1/config/me/permissions'),
    // Logged out there is nothing to ask: the layout is already on its way
    // to the Portal login (a request without a token is only a 403).
    enabled: hasSession(),
    staleTime: 60_000,
    retry: 1,
  })
  const isSystemAdmin = role === 'system_admin' || !!query.data?.roles.includes('system_admin')
  const held = (key: string): boolean => query.data?.permissions?.[key] === true
  // As the server: a child key counts only with its parent (sales.read), and a narrow key through the broad key that
  // includes it — a button it would refuse is not offered.
  const own = holds(held)
  const can = (key: string): boolean => isSystemAdmin || (own(key) && (key === PARENT || held(PARENT)))
  const canAny = (keys: readonly string[]): boolean => keys.some(can)
  return { ...query, isSystemAdmin, can, canAny }
}
