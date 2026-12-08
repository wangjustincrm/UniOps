import { useCallback, useState, type ReactNode } from 'react'
import { AlertTriangle, Info, X } from 'lucide-react'
import { Button, IconButton } from './button'
import { Alert } from './feedback'
import { ConfirmDialog, Modal } from './overlay'

/**
 * In-page confirm / notice for every module (ISS-0339). Never use the
 * browser's confirm(), alert() or prompt(): they look different in every
 * browser, cannot be styled and block the whole page.
 *
 *   const dlg = useConfirmDialog()
 *   // a) the dialog runs the action (busy button; a failure shows in the dialog)
 *   dlg.ask({ title, message, confirmLabel, onConfirm: doIt })
 *   // b) in an async flow, where `if (!confirm(...)) return` used to be
 *   if (!(await dlg.confirm({ title, message, confirmLabel }))) return
 *   // c) where alert() used to be; waits for OK
 *   await dlg.notify({ title, message })
 *   …and render {dlg.dialog} once in the component.
 *
 * Escape, Cancel and the close button answer "no" and do nothing.
 * A short result next to the button that caused it: <ActionMessage>.
 */

export interface AskOptions {
  /** Short heading, e.g. "Cancel GR". */
  title: string
  /** The document it acts on, e.g. its number. */
  subtitle?: ReactNode
  /** The question, word for word. */
  message: ReactNode
  confirmLabel: string
  /** The dismiss button; "Cancel" unless the action itself is a cancel. */
  cancelLabel?: string
  /** danger for destructive actions (delete / cancel / void), primary otherwise. */
  tone?: 'danger' | 'primary'
  /** What the confirm button does. While a returned promise is pending the
   *  button is disabled; if it throws, the message is shown in the dialog and
   *  the dialog stays open; otherwise the dialog closes. */
  onConfirm: () => unknown
  /** Shown when the action throws something without a message. */
  failureFallback?: string
  /** Extra content between message and buttons (e.g. a reason field). */
  children?: ReactNode
  confirmDisabled?: boolean
}

export type ConfirmOptions = Omit<AskOptions, 'onConfirm' | 'failureFallback'>

export interface NoticeOptions {
  title: string
  message: ReactNode
  /** warning: something went only half right; error: it failed; info: just so you know. */
  tone?: 'warning' | 'error' | 'info'
}

/** A message with a single OK, where alert() used to be. */
export function NoticeDialog({ title, message, tone = 'warning', onClose, stacked }: NoticeOptions & {
  onClose: () => void
  stacked?: boolean
}) {
  const icon = tone === 'info'
    ? <Info className="text-info-fg" />
    : <AlertTriangle className={tone === 'error' ? 'text-danger-fg' : 'text-warning-fg'} />
  return (
    <Modal
      open
      stacked={stacked}
      onClose={onClose}
      size="sm"
      title={title}
      icon={icon}
      footer={<Button type="button" size="sm" onClick={onClose} data-autofocus>OK</Button>}
    >
      <div className="whitespace-pre-line text-sm text-fg-secondary">{message}</div>
    </Modal>
  )
}

type Pending =
  | { kind: 'ask'; options: AskOptions }
  | { kind: 'confirm'; options: ConfirmOptions; resolve: (ok: boolean) => void }
  | { kind: 'notice'; options: NoticeOptions; resolve: () => void }

/** One dialog slot per component: ask / confirm / notify. Dialogs open
 *  `stacked`, so a confirm asked from inside another dialog covers it. */
export function useConfirmDialog() {
  const [pending, setPending] = useState<Pending | null>(null)

  const ask = useCallback((options: AskOptions) => setPending({ kind: 'ask', options }), [])
  const confirm = useCallback((options: ConfirmOptions) => new Promise<boolean>((resolve) => {
    setPending({ kind: 'confirm', options, resolve })
  }), [])
  const notify = useCallback((options: NoticeOptions) => new Promise<void>((resolve) => {
    setPending({ kind: 'notice', options, resolve })
  }), [])

  // Answer and close only the dialog the button belongs to. ConfirmDialog calls
  // onConfirm, then onClose a moment later; by then the caller may already have
  // opened the next dialog (`if (await dlg.confirm(…)) await dlg.notify(…)`),
  // and that one must stay open.
  const settle = useCallback((p: Pending, ok: boolean) => {
    if (p.kind === 'confirm') p.resolve(ok)
    else if (p.kind === 'notice') p.resolve()
    setPending((cur) => (cur === p ? null : cur))
  }, [])

  let dialog: ReactNode = null
  const p = pending
  if (p?.kind === 'notice') {
    dialog = <NoticeDialog {...p.options} stacked onClose={() => settle(p, true)} />
  } else if (p) {
    const { onConfirm, failureFallback, ...rest } = p.kind === 'ask'
      ? p.options
      : { ...p.options, onConfirm: undefined, failureFallback: undefined }
    dialog = (
      <ConfirmDialog
        {...rest}
        stacked
        failureFallback={failureFallback ?? 'The action failed'}
        // confirm(): answer yes first, so the close that follows answers nothing.
        onConfirm={p.kind === 'ask' ? onConfirm! : () => settle(p, true)}
        onClose={() => settle(p, false)}
      />
    )
  }

  return { ask, confirm, notify, dialog }
}

/** Only the OK message: `await notice.show({ title, message })`. */
export function useNoticeDialog() {
  const { notify, dialog } = useConfirmDialog()
  return { show: notify, notify, dialog }
}

/** A result or refusal shown on the page next to the action that caused it,
 *  where pages used to call alert(). */
export function ActionMessage({ tone = 'error', children, onDismiss, className }: {
  /** error: it failed; warning: done in part; success: done. */
  tone?: 'error' | 'warning' | 'success'
  children: ReactNode
  onDismiss?: () => void
  className?: string
}) {
  return (
    <Alert
      tone={tone === 'error' ? 'danger' : tone}
      className={className}
      action={onDismiss && (
        <IconButton type="button" label="Dismiss" icon={<X className="h-3.5 w-3.5" />} size="icon-xs" variant="subtle"
          className="-my-1 text-current opacity-70 hover:opacity-100" onClick={onDismiss} />
      )}
    >
      {children}
    </Alert>
  )
}
