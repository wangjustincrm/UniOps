// Inventory → Settings (design §7.5). Everyone with inventory.view can read
// it (the comparison depends on these choices, so they must be visible);
// every write control — Refresh, Save, Add, Edit, Remove — appears only with
// inventory.admin, which is also what inventory-api enforces.
import { ShieldAlert } from 'lucide-react'
import { usePermissions, PERM_ADMIN } from '@/hooks/usePermissions'
import { SyncStatusCard } from './SyncStatusCard'
import { ParametersCard } from './ParametersCard'
import { WarehouseClassesCard } from './WarehouseClassesCard'
import { NoBatchMaterialsCard } from './NoBatchMaterialsCard'
import { PageTitle } from '@uniops/shell'

export default function SettingsPage() {
  const perms = usePermissions()
  const canAdmin = perms.can(PERM_ADMIN)

  return (
    <div className="space-y-6">
      <div>
        <PageTitle>Settings</PageTitle>
        {!canAdmin && (
          <p className="mt-1 flex items-center gap-1.5 text-sm text-fg-muted">
            <ShieldAlert aria-hidden className="h-4 w-4" />
            Read-only — changing these settings needs inventory.admin.
          </p>
        )}
      </div>
      <SyncStatusCard canAdmin={canAdmin} source="nc" />
      <SyncStatusCard canAdmin={canAdmin} source="wms" />
      <ParametersCard canAdmin={canAdmin} />
      <WarehouseClassesCard canAdmin={canAdmin} />
      <NoBatchMaterialsCard canAdmin={canAdmin} />
    </div>
  )
}
