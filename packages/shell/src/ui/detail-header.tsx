import React from 'react'
import {
  AlertTriangle, ArrowLeft, Ban, CalendarPlus, Check, CheckCheck, CheckCircle2, Copy, CornerUpLeft,
  CreditCard, Download, ExternalLink, Eye, GitBranch, GitMerge, HandCoins, History, KeyRound, Landmark, Lock, LockOpen, LogIn,
  LogOut, Mail, Pencil, Plus, Power, PowerOff, Printer, RefreshCw, RotateCcw, Save, Send, ShieldAlert, ShoppingCart,
  Trash2, Truck, Undo2, Upload, UserPlus, Warehouse, Wrench, X, XCircle, type LucideIcon,
} from 'lucide-react'
import { cn } from '../lib/cn'
import { Button, type ButtonProps } from './button'
import { cardClass } from './card'

/**
 * The header of every detail page (ISS-0340): back button, document number +
 * status, one or two lines under it, the page's actions on the right, and the
 * refusal of the last action under all of it.
 *
 *   <DetailHeader
 *     back={<BackLink to="/pr"><DetailBackButton>Back to PR List</DetailBackButton></BackLink>}
 *     title={pr.number} status={<StatusBadge status={pr.status} />}
 *     subtitle={<>{pr.title} — {pr.vendor_name}</>}
 *     actions={<><DocAction action="edit" onClick={…}>Edit</DocAction>…</>}
 *     error={actionError}
 *   />
 *
 * Rule (Cassie, 08/12/2026, rule A): every action button in a detail header
 * has an icon, and the same action has the same icon and colour in every
 * module. Use <DocAction>, never a bare <Button>, so the icon comes from one map.
 * On a phone the actions move under the title and wrap.
 */

/** Same action → same icon and colour everywhere: the detail header here, table
 *  rows in <RowAction>. */
const ACTIONS = {
  // change / move the document
  edit: { icon: Pencil, variant: 'secondary' },
  submit: { icon: Send, variant: 'primary' },
  recall: { icon: RotateCcw, variant: 'secondary' },
  withdraw: { icon: Ban, variant: 'danger-outline' },
  cancel: { icon: XCircle, variant: 'danger-outline' },
  delete: { icon: Trash2, variant: 'danger-outline' },
  reverse: { icon: Undo2, variant: 'danger-outline' },
  void: { icon: Ban, variant: 'danger-outline' },
  revoke: { icon: Ban, variant: 'danger-outline' },
  revise: { icon: GitBranch, variant: 'primary' },
  // decisions
  approve: { icon: Check, variant: 'success' },
  reject: { icon: X, variant: 'danger-outline' },
  return: { icon: CornerUpLeft, variant: 'warning-outline' },
  confirm: { icon: CheckCircle2, variant: 'primary' },
  complete: { icon: CheckCheck, variant: 'secondary' },
  flag: { icon: AlertTriangle, variant: 'warning-outline' },
  close: { icon: Lock, variant: 'secondary' },
  reopen: { icon: LockOpen, variant: 'secondary' },
  activate: { icon: Power, variant: 'secondary' },
  deactivate: { icon: PowerOff, variant: 'danger-outline' },
  // follow-on documents and links
  create: { icon: Plus, variant: 'primary' },
  view: { icon: Eye, variant: 'secondary' },
  open: { icon: ExternalLink, variant: 'secondary' },
  history: { icon: History, variant: 'secondary' },
  copy: { icon: Copy, variant: 'secondary' },
  match: { icon: GitMerge, variant: 'secondary' },
  assign: { icon: UserPlus, variant: 'secondary' },
  order: { icon: ShoppingCart, variant: 'primary' },
  receive: { icon: Warehouse, variant: 'secondary' },
  collect: { icon: Truck, variant: 'secondary' },
  pay: { icon: CreditCard, variant: 'secondary' },
  receipt: { icon: HandCoins, variant: 'secondary' },
  settle: { icon: Landmark, variant: 'secondary' },
  book: { icon: CalendarPlus, variant: 'primary' },
  // people / visits
  'check-in': { icon: LogIn, variant: 'primary' },
  'check-out': { icon: LogOut, variant: 'secondary' },
  'reset-password': { icon: KeyRound, variant: 'secondary' },
  // files and messages
  print: { icon: Printer, variant: 'secondary' },
  download: { icon: Download, variant: 'secondary' },
  upload: { icon: Upload, variant: 'secondary' },
  send: { icon: Mail, variant: 'secondary' },
  // other
  save: { icon: Save, variant: 'primary' },
  refresh: { icon: RefreshCw, variant: 'secondary' },
  undo: { icon: Undo2, variant: 'secondary' },
  exclude: { icon: Ban, variant: 'secondary' },
  status: { icon: ShieldAlert, variant: 'secondary' },
  maintain: { icon: Wrench, variant: 'secondary' },
} as const satisfies Record<string, { icon: LucideIcon; variant: NonNullable<ButtonProps['variant']> }>

export type DocActionKind = keyof typeof ACTIONS

/** Danger actions keep their red outline even when a page asks otherwise. */
const ALWAYS_RED: ReadonlySet<DocActionKind> = new Set(['withdraw', 'cancel', 'delete', 'reverse', 'reject', 'deactivate', 'void', 'revoke'])

export function docActionIcon(action: DocActionKind): LucideIcon {
  return ACTIONS[action].icon
}

export interface DocActionProps extends Omit<ButtonProps, 'variant'> {
  /** What the button does; picks the icon and the colour. */
  action: DocActionKind
  /** Only to make a non-danger action the page's one main (primary) step, or quieter (secondary). */
  variant?: 'primary' | 'secondary'
}

/** An action button of a detail header: icon + text, from the shared map. */
export const DocAction = React.forwardRef<HTMLButtonElement, DocActionProps>(
  ({ action, variant, size = 'sm', type = 'button', loading, children, ...props }, ref) => {
    const spec = ACTIONS[action]
    const Icon = spec.icon
    const v = ALWAYS_RED.has(action) ? spec.variant : (variant ?? spec.variant)
    return (
      <Button ref={ref} type={type} variant={v} size={size} loading={loading} data-doc-action={action} {...props}>
        {!loading && <Icon aria-hidden className="h-3.5 w-3.5" />}
        {children}
      </Button>
    )
  },
)
DocAction.displayName = 'DocAction'

/** The back button of a detail header. Wrap it in the module's BackLink, or give it onClick. */
export const DetailBackButton = React.forwardRef<HTMLButtonElement, Omit<ButtonProps, 'variant' | 'size'>>(
  ({ children, type = 'button', ...props }, ref) => (
    <Button ref={ref} type={type} variant="ghost" size="sm" {...props}>
      <ArrowLeft aria-hidden className="h-4 w-4" />
      {children}
    </Button>
  ),
)
DetailBackButton.displayName = 'DetailBackButton'

export interface DetailHeaderProps {
  /** <DetailBackButton>, usually inside the module's BackLink. */
  back?: React.ReactNode
  /** The document number or name. */
  title: React.ReactNode
  /** Status badge(s) next to the title. */
  status?: React.ReactNode
  /** One or two lines under the title (what it is, who, when). */
  subtitle?: React.ReactNode
  /** <DocAction> buttons. */
  actions?: React.ReactNode
  /** Notices that belong to the header (e.g. "Over budget"), under the title block. */
  children?: React.ReactNode
  /** The refusal of the last header action. */
  error?: React.ReactNode
  className?: string
}

export function DetailHeader({ back, title, status, subtitle, actions, children, error, className }: DetailHeaderProps) {
  return (
    <header className={cn(cardClass({ inset: true }), 'px-6 py-4', className)}>
      {back && <div className="-ml-3 mb-2 flex items-center">{back}</div>}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="break-words text-xl font-semibold text-fg">{title}</h1>
            {status}
          </div>
          {subtitle && <div className="mt-1 text-sm text-fg-secondary">{subtitle}</div>}
        </div>
        {actions && (
          <div data-detail-actions className="flex flex-wrap items-center gap-2 empty:hidden sm:max-w-[60%] sm:justify-end">
            {actions}
          </div>
        )}
      </div>
      {/* empty:hidden — a page's conditions may all be false; then no gap. */}
      {children && <div className="mt-3 empty:hidden">{children}</div>}
      {error && (
        <div role="alert" className="mt-3 whitespace-pre-line rounded-lg border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
          {error}
        </div>
      )}
    </header>
  )
}
