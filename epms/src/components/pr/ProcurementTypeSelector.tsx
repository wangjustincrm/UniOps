import { Building2, Hammer, Package, Ruler, ShoppingCart, Wrench, type LucideIcon } from 'lucide-react'
import { ChoiceCard, Badge } from '@uniops/shell'
import { cn } from '@/lib/utils'
import type { ProcurementType } from '@/types'

// Exported for procurementTypes.test.ts. Which types are selectable is a fact
// about this file alone — the API accepts 1..6 — so the assistant's description
// of type 1 as "not yours to raise" is pinned against it here.
export const TYPES: Array<{
  type: ProcurementType
  icon: LucideIcon
  label: string
  sublabel: string
  noBudget?: boolean
  disabled?: boolean
}> = [
  { type: 1, icon: Package, label: 'Type 1', sublabel: 'Raw Mat. / Packaging', noBudget: true, disabled: true },
  { type: 2, icon: ShoppingCart, label: 'Type 2', sublabel: 'Misc / Consumables' },
  { type: 3, icon: Wrench, label: 'Type 3', sublabel: 'Spare Parts' },
  { type: 4, icon: Hammer, label: 'Type 4', sublabel: 'Service' },
  { type: 5, icon: Building2, label: 'Type 5', sublabel: 'Fixed Asset' },
  { type: 6, icon: Ruler, label: 'Type 6', sublabel: 'Project-Related' },
]

/** Why the Type 1 tile cannot be picked (PRD §2, §3.2.1). */
const TYPE1_REASON =
  'Raw material and packaging are ordered in the ERP (NC); their POs arrive in EPMS from NC, so no PR is raised here.'

interface ProcurementTypeSelectorProps {
  value: ProcurementType | null
  onChange: (type: ProcurementType) => void
}

export function ProcurementTypeSelector({ value, onChange }: ProcurementTypeSelectorProps) {
  return (
    <div className="grid grid-cols-3 gap-3 lg:grid-cols-6">
      {TYPES.map(({ type, icon: Icon, label, sublabel, noBudget, disabled }) => {
        const selected = value === type
        return (
          <ChoiceCard
            key={type}
            selected={selected}
            disabled={disabled}
            // Type 1 is greyed out (PRD §2): say why on the tile, not only
            // by its colour (ISS-0452 E). A disabled ChoiceCard keeps its
            // pointer events, so the hover text shows too.
            title={disabled ? TYPE1_REASON : undefined}
            onClick={() => onChange(type)}
            className="items-center gap-1.5 p-3 text-center"
          >
            <Icon aria-hidden className={cn('h-5 w-5 stroke-[1.5]', selected ? 'text-accent-fg' : 'text-fg-muted')} />
            <span className="text-xs font-semibold text-fg">{label}</span>
            <span className="text-2xs leading-tight text-fg-muted">{sublabel}</span>
            {disabled && (
              <span className="text-2xs leading-tight text-fg-muted">Ordered in NC, not here</span>
            )}
            {noBudget && !disabled && (
              <Badge variant="success" size="sm" className="mt-0.5">
                No Budget Check
              </Badge>
            )}
          </ChoiceCard>
        )
      })}
    </div>
  )
}
