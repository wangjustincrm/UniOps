// Who may open an MRP read screen (MRP.md FR-ACC-02: "Every read screen
// requires mrp.report.view"). System Admin always may — the same rule the
// Portal's MRP tile (PortalHome) and mrp-api's require_permission apply.
//
// Most MRP pages get this for free: their reads are mrp-api endpoints gated
// on mrp.report.view, so the server answers 403. A page whose data comes from
// elsewhere — Supply Parameters reads MDM's /material-suppliers, which is open
// to any signed-in user by design — has to check it itself (ISS-0424).
import type { MyPermissions } from '@/hooks/usePermissions'

export function canViewMrpReports(perms: MyPermissions | undefined): boolean {
  if (!perms) return false
  return perms.roles.includes('system_admin') || !!perms.permissions['mrp.report.view']
}
