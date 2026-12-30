/** A dialog that asks for a short note before an action (send back, remove a row). */
import { useState } from 'react'
import { Button, Modal, Textarea } from '@uniops/shell'

export interface NoteDialogProps {
  title: string
  message: string
  confirmLabel: string
  placeholder?: string
  /** The note must not be empty. */
  required?: boolean
  maxLength: number
  busy: boolean
  error?: string | null
  onConfirm: (note: string) => void
  onClose: () => void
}

export function NoteDialog({
  title, message, confirmLabel, placeholder, required, maxLength, busy, error, onConfirm, onClose,
}: NoteDialogProps) {
  const [note, setNote] = useState('')
  const blank = note.trim() === ''
  return (
    <Modal
      open
      onClose={onClose}
      busy={busy}
      title={title}
      closeOnEscape={false}
      size="full"
      className="max-w-md"
      footer={<>
        <Button variant="secondary" size="sm" type="button" onClick={onClose} disabled={busy}>Cancel</Button>
        <Button size="sm" type="button" loading={busy} disabled={busy || (required && blank)}
          onClick={() => onConfirm(note.trim())}>
          {confirmLabel}
        </Button>
      </>}
    >
      <p className="text-sm text-fg-secondary">{message}</p>
      <Textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={4}
        maxLength={maxLength}
        placeholder={placeholder}
        className="mt-3 w-full"
        autoFocus
      />
      {error && <p className="mt-2 text-sm text-danger-fg">{error}</p>}
    </Modal>
  )
}
