import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { AlertTriangle, Info, X } from 'lucide-react'
import { Button, IconButton } from './button'
import { Alert } from './feedback'
import { cn } from '../lib/cn'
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

/** One follow-up step a result offers, e.g. "Recalculate now" after a save
 *  that does not re-plan by itself. Clicking it runs the step and closes the
 *  message. */
export interface ActionMessageAction {
  label: string
  onClick: () => void
}

/** A result or refusal shown on the page next to the action that caused it,
 *  where pages used to call alert() or show a pop-up (toast). It stays until
 *  the user closes it (UI-MSG-001): someone who steps away can still see
 *  whether the action worked. */
export function ActionMessage({ tone = 'error', children, onDismiss, action, className }: {
  /** error: it failed; warning: done in part; success: done. */
  tone?: 'error' | 'warning' | 'success'
  children: ReactNode
  onDismiss?: () => void
  action?: ActionMessageAction
  className?: string
}) {
  const buttons = (action || onDismiss) && (
    <div className="-my-1 flex items-center gap-1">
      {action && (
        <Button type="button" size="xs" variant="secondary"
          onClick={() => { action.onClick(); onDismiss?.() }}>
          {action.label}
        </Button>
      )}
      {onDismiss && (
        <IconButton type="button" label="Dismiss" icon={<X className="h-3.5 w-3.5" />} size="icon-xs" variant="subtle"
          className="text-current opacity-70 hover:opacity-100" onClick={onDismiss} />
      )}
    </div>
  )
  return (
    <Alert
      tone={tone === 'error' ? 'danger' : tone}
      className={className}
      action={buttons}
    >
      {children}
    </Alert>
  )
}

export interface ActionMessageItem {
  id: number
  tone: 'error' | 'warning' | 'success'
  message: ReactNode
  action?: ActionMessageAction
  /** What the message is about (e.g. one week): a newer message on the same
   *  topic replaces the older one, even when the text differs. */
  topic?: string
}

/** How many results one area keeps at a time; older ones go first. */
const MAX_MESSAGES = 3

/**
 * Results of the actions in one area of a page (a page, a card, a section).
 *
 *   const msgs = useActionMessages()
 *   msgs.success('Saved.')                    // or msgs.error(text), msgs.warning(text)
 *   msgs.success('Saved.', { label: 'Recalculate now', onClick: recalc })
 *   msgs.success('W33 unmarked…', action, 'week:2026-08-08')  // replaces the last W33 message
 *   …and render <ActionMessages {...msgs.props} /> next to that area's buttons.
 *
 * Messages stay until closed (UI-MSG-001); the same text again, or a message
 * on the same topic, replaces the earlier one, and only the newest few are kept.
 */
export function useActionMessages() {
  const [messages, setMessages] = useState<ActionMessageItem[]>([])
  const nextId = useRef(1)

  const dismiss = useCallback((id: number) => {
    setMessages((prev) => prev.filter((m) => m.id !== id))
  }, [])
  const clear = useCallback(() => setMessages([]), [])
  const push = useCallback((tone: ActionMessageItem['tone'], message: ReactNode, action?: ActionMessageAction, topic?: string) => {
    const id = nextId.current++
    setMessages((prev) => [
      ...prev.filter((m) => !(typeof message === 'string' && m.message === message)
        && !(topic !== undefined && m.topic === topic)),
      { id, tone, message, action, topic },
    ].slice(-MAX_MESSAGES))
    return id
  }, [])
  const success = useCallback((message: ReactNode, action?: ActionMessageAction, topic?: string) => push('success', message, action, topic), [push])
  const warning = useCallback((message: ReactNode, action?: ActionMessageAction, topic?: string) => push('warning', message, action, topic), [push])
  const error = useCallback((message: ReactNode, action?: ActionMessageAction, topic?: string) => push('error', message, action, topic), [push])

  return { messages, push, success, warning, error, dismiss, clear, props: { messages, onDismiss: dismiss } }
}

/** The results kept by useActionMessages, newest last. A new result is
 *  scrolled into view, so it is seen even when the page was scrolled away. */
export function ActionMessages({ messages, onDismiss, className }: {
  messages: ActionMessageItem[]
  onDismiss: (id: number) => void
  className?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const newest = messages.length ? messages[messages.length - 1].id : 0
  useEffect(() => {
    if (newest) box.current?.lastElementChild?.scrollIntoView?.({ block: 'nearest' })
  }, [newest])
  if (messages.length === 0) return null
  return (
    <div ref={box} className={cn('flex flex-col gap-2', className)}>
      {messages.map((m) => (
        <ActionMessage key={m.id} tone={m.tone} action={m.action} onDismiss={() => onDismiss(m.id)}>
          {m.message}
        </ActionMessage>
      ))}
    </div>
  )
}
