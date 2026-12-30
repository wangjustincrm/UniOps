import React from 'react'
import { cn } from '../lib/cn'
import { Button, buttonVariants, type ButtonProps } from './button'
import { docActionIcon, type DocActionKind } from './detail-header'

/**
 * A button in a table row (ISS-0441): icon + text, the icon from the same map
 * as the detail header (<DocAction>), so View / Edit / Void … look the same in
 * every list of every module. The page only says what the button does.
 *
 *   <TableActions>
 *     <RowAction as={Link} action="view" to={`/pr/${pr.id}`}>View</RowAction>
 *     <RowAction action="void" onClick={…}>Void</RowAction>
 *   </TableActions>
 *
 * Rule (Cassie, 18/12/2026): normal actions, Approve included, are accent text
 * without a border; Reject is always red; actions that void, withdraw, cancel
 * or delete are grey and turn red under the mouse, and ask first in the Shell
 * confirm dialog. Icon only (<IconButton>) is for master-data and settings
 * tables where every icon in the cell is a pencil, a bin or an eye; one cell
 * never mixes the two.
 */
const RED_ON_HOVER: ReadonlySet<DocActionKind> = new Set(['withdraw', 'cancel', 'delete', 'reverse', 'deactivate', 'void', 'revoke'])

function rowVariant(action: DocActionKind): NonNullable<ButtonProps['variant']> {
  if (action === 'reject') return 'danger-text'
  return RED_ON_HOVER.has(action) ? 'danger-ghost' : 'ghost'
}

type RowActionOwn = {
  /** What the button does; picks the icon and the colour. */
  action: DocActionKind
  /** While true the spinner takes the icon's place and the button is off. */
  loading?: boolean
}

export type RowActionProps<T extends React.ElementType = 'button'> =
  RowActionOwn & { as?: T } & Omit<React.ComponentPropsWithoutRef<T>, keyof RowActionOwn | 'as'>

export function RowAction<T extends React.ElementType = 'button'>({ action, as, loading, ...rest }: RowActionProps<T>) {
  const { className, children, ...props } = rest as { className?: string; children?: React.ReactNode }
  const Icon = docActionIcon(action)
  const icon = <Icon aria-hidden className="h-3.5 w-3.5 shrink-0" />
  const variant = rowVariant(action)
  const cls = cn('gap-1.5 px-2', className)
  if (as && as !== 'button') {
    const As = as as React.ElementType
    return <As className={cn(buttonVariants({ variant, size: 'xs' }), cls)} data-row-action={action} {...props}>{icon}{children}</As>
  }
  return (
    <Button type="button" variant={variant} size="xs" className={cls} loading={loading} icon={icon} data-row-action={action} {...props}>
      {children}
    </Button>
  )
}
