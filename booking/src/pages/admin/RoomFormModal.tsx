/**
 * RoomFormModal — create / edit a meeting room.
 *
 * Image upload is wired to file-api (Task 18): selecting a file immediately
 * uploads it and appends the returned id to image_file_ids. Existing ids are
 * preserved on edit so removing and re-saving does not wipe existing images.
 */
import { useState, useEffect, useId, useRef } from 'react'
import { AlertCircle, ImagePlus, Trash2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  useAdminCreateRoom,
  useAdminUpdateRoom,
  uploadRoomImage,
} from '@/services/api'
import type { RoomOut, RoomCreate, RoomUpdate } from '@/lib/types'
import {
  EQUIPMENT_OPTIONS,
  EQUIPMENT_LABELS,
  ROOM_TYPES,
  ROOM_TYPE_LABELS,
} from '@/lib/types'
import { ApiError } from '@/lib/api'
import { AuthImage } from '@/components/AuthImage'

import { Checkbox, FileInput, Input, Select, Textarea, Button, Modal } from '@uniops/shell'
// ── File-api base URL (image upload goes straight to file-api) ────────────────

const FILE_API_BASE = (import.meta.env.VITE_FILE_API_URL as string | undefined) ?? ''

interface Props {
  room?: RoomOut | null
  onClose: () => void
  onSaved: (room: RoomOut) => void
}

const EMPTY_FORM: RoomCreate = {
  name: '',
  code: '',
  floor: '',
  area: '',
  capacity: 1,
  equipment: [],
  room_type: 'standard',
  open_time_start: '',
  open_time_end: '',
  advance_booking_days: undefined,
  owner_department: '',
  notes: '',
  image_file_ids: [],
}

function roomToForm(room: RoomOut): RoomCreate {
  return {
    name: room.name,
    code: room.code,
    floor: room.floor ?? '',
    area: room.area ?? '',
    capacity: room.capacity,
    equipment: room.equipment,
    room_type: room.room_type,
    open_time_start: room.open_time_start?.slice(0, 5) ?? '',
    open_time_end: room.open_time_end?.slice(0, 5) ?? '',
    advance_booking_days: room.advance_booking_days ?? undefined,
    owner_department: room.owner_department ?? '',
    notes: room.notes ?? '',
    image_file_ids: room.image_file_ids,
  }
}

function nullify(v: string | undefined): string | null {
  return v && v.trim() ? v.trim() : null
}

export function RoomFormModal({ room, onClose, onSaved }: Props) {
  const isEdit = !!room
  const formId = useId()
  const [form, setForm] = useState<RoomCreate>(room ? roomToForm(room) : EMPTY_FORM)
  const [error, setError] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const formRef = useRef<HTMLFormElement>(null)
  // Stable doc_id for file-api uploads: for edit use the room id;
  // for new rooms, generate a client-side UUID once per modal session so all
  // images uploaded before save share the same doc_id.
  const docIdRef = useRef<string>(room?.id ?? crypto.randomUUID())
  // Thumbnails of images picked in this session, from the local file itself:
  // they are not on the room yet, so booking-api's room image endpoint does not
  // serve them until the room is saved (ISS-0312).
  const [localPreviews, setLocalPreviews] = useState<Record<string, string>>({})
  const localPreviewsRef = useRef<Record<string, string>>({})
  useEffect(() => () => {
    Object.values(localPreviewsRef.current).forEach((u) => URL.revokeObjectURL(u))
  }, [])

  useEffect(() => {
    setForm(room ? roomToForm(room) : EMPTY_FORM)
    setError(null)
    setUploadError(null)
  }, [room])

  const createMut = useAdminCreateRoom()
  const updateMut = useAdminUpdateRoom(room?.id ?? '')

  const isPending = createMut.isPending || updateMut.isPending

  function setField<K extends keyof RoomCreate>(key: K, value: RoomCreate[K]) {
    setForm((prev) => ({ ...prev, [key]: value }))
  }

  function toggleEquipment(item: string) {
    setForm((prev) => ({
      ...prev,
      equipment: prev.equipment?.includes(item)
        ? (prev.equipment ?? []).filter((e) => e !== item)
        : [...(prev.equipment ?? []), item],
    }))
  }

  async function handleImageSelect(e: React.ChangeEvent<HTMLInputElement>) {
    const files = Array.from(e.target.files ?? [])
    if (files.length === 0) return
    // Reset the input so the same file can be re-selected if needed
    if (fileInputRef.current) fileInputRef.current.value = ''
    setUploadError(null)
    setUploading(true)
    try {
      const ids = await Promise.all(files.map((f) => uploadRoomImage(f, docIdRef.current)))
      // MUST append — never replace — so existing room images are preserved on edit.
      setForm((prev) => ({
        ...prev,
        image_file_ids: [...(prev.image_file_ids ?? []), ...ids],
      }))
      const next = { ...localPreviewsRef.current }
      ids.forEach((id, i) => { next[id] = URL.createObjectURL(files[i]) })
      localPreviewsRef.current = next
      setLocalPreviews(next)
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : 'Image upload failed.')
    } finally {
      setUploading(false)
    }
  }

  function removeImage(id: string) {
    setForm((prev) => ({
      ...prev,
      image_file_ids: (prev.image_file_ids ?? []).filter((fid) => fid !== id),
    }))
  }

  // The message is at the top of the form, which may be scrolled out of view.
  function showError(message: string) {
    setError(message)
    formRef.current?.scrollTo({ top: 0 })
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault()
    setError(null)

    // `required` lets spaces through; the server refuses them too (BK-ROOM-02).
    const name = form.name.trim()
    const code = form.code.trim()
    if (!name || !code) {
      showError(!name && !code ? 'Name and Code are required.' : !name ? 'Name is required.' : 'Code is required.')
      return
    }

    const payload: RoomCreate = {
      ...form,
      name,
      code,
      floor: nullify(form.floor as string | undefined),
      area: nullify(form.area as string | undefined),
      open_time_start: nullify(form.open_time_start as string | undefined),
      open_time_end: nullify(form.open_time_end as string | undefined),
      owner_department: nullify(form.owner_department as string | undefined),
      notes: nullify(form.notes as string | undefined),
      // null, not undefined: an undefined field is not sent, so an emptied box
      // kept the old value (ISS-0395). Blank = system default (BK-ROOM-04).
      advance_booking_days: form.advance_booking_days || null,
    }

    if (payload.open_time_start && payload.open_time_end && payload.open_time_start >= payload.open_time_end) {
      showError('Open Time Start must be earlier than Open Time End.')
      return
    }

    try {
      if (isEdit && room) {
        const updatePayload: RoomUpdate = { ...payload }
        const updated = await updateMut.mutateAsync(updatePayload)
        onSaved(updated)
      } else {
        const created = await createMut.mutateAsync(payload)
        onSaved(created)
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        showError('Room code already exists. Choose a different code.')
      } else if (err instanceof Error) {
        showError(err.message)
      } else {
        showError('An unexpected error occurred.')
      }
    }
  }

  const modal = (
    <Modal
      open
      onClose={onClose}
      title={isEdit ? 'Edit Room' : 'New Room'}
      // Closes by Cancel / the close button only, as before.
      closeOnEscape={false}
      size="full"
      className="max-w-2xl"
      bodyClassName="flex min-h-0 flex-col p-0"
      footer={<>
        <Button variant="secondary" size="sm"
          type="button"
          onClick={onClose}
          disabled={isPending}
        >
          Cancel
        </Button>
        <Button size="sm"
          type="submit"
          form={formId}
          disabled={isPending}
          loading={isPending}
        >
          {isEdit ? 'Save Changes' : 'Create Room'}
        </Button>
      </>}
    >
        {/* Scrollable body */}
        <form ref={formRef} id={formId} onSubmit={handleSubmit} className="overflow-y-auto flex-1 px-6 py-4 space-y-4">
          {error && (
            <div className="flex items-center gap-2 rounded-md border border-danger-line bg-danger-soft px-3 py-2 text-sm text-danger-fg">
              <AlertCircle className="h-4 w-4 shrink-0" />
              {error}
            </div>
          )}

          {/* Name + Code */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Name <span className="text-danger-fg">*</span></label>
              <Input
                required
                value={form.name}
                onChange={(e) => setField('name', e.target.value)}
                className="w-full"
                placeholder="Conference Room A"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Code <span className="text-danger-fg">*</span></label>
              <Input
                required
                value={form.code}
                onChange={(e) => setField('code', e.target.value.toUpperCase())}
                className="w-full"
                placeholder="CR-A"
              />
            </div>
          </div>

          {/* Location */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Floor</label>
              <Input
                value={form.floor as string ?? ''}
                onChange={(e) => setField('floor', e.target.value)}
                className="w-full"
                placeholder="2"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Area</label>
              <Input
                value={form.area as string ?? ''}
                onChange={(e) => setField('area', e.target.value)}
                className="w-full"
                placeholder="East Wing"
              />
            </div>
          </div>

          {/* Capacity + Type */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Capacity <span className="text-danger-fg">*</span></label>
              <Input
                required
                type="number"
                min={1}
                value={form.capacity}
                onChange={(e) => setField('capacity', Number(e.target.value))}
                className="w-full"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Room Type</label>
              <Select
                value={form.room_type}
                onChange={(e) => setField('room_type', e.target.value)}
                className="w-full"
              >
                {ROOM_TYPES.map((t) => (
                  <option key={t} value={t}>{ROOM_TYPE_LABELS[t]}</option>
                ))}
              </Select>
            </div>
          </div>

          {/* Equipment */}
          <div>
            <label className="block text-xs font-medium text-fg-secondary mb-1">Equipment</label>
            <div className="flex flex-wrap gap-2">
              {EQUIPMENT_OPTIONS.map((item) => {
                const checked = (form.equipment ?? []).includes(item)
                return (
                  <label
                    key={item}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs cursor-pointer transition-colors',
                      checked
                        ? 'border-primary-700 bg-primary-700/10 text-primary-700 font-medium'
                        : 'border-line-strong bg-surface text-fg-secondary hover:border-fg-faint',
                    )}
                  >
                    <Checkbox
                     
                      className="sr-only"
                      checked={checked}
                      onChange={() => toggleEquipment(item)}
                    />
                    {EQUIPMENT_LABELS[item]}
                  </label>
                )
              })}
            </div>
          </div>

          {/* Open hours */}
          <div className="grid grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Open Time Start</label>
              <Input
                type="time"
                value={form.open_time_start as string ?? ''}
                onChange={(e) => setField('open_time_start', e.target.value)}
                className="w-full"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-fg-secondary mb-1">Open Time End</label>
              <Input
                type="time"
                value={form.open_time_end as string ?? ''}
                onChange={(e) => setField('open_time_end', e.target.value)}
                className="w-full"
              />
            </div>
          </div>

          {/* Advance booking days */}
          <div>
            <label className="block text-xs font-medium text-fg-secondary mb-1">Advance Booking Days</label>
            <Input
              type="number"
              min={0}
              value={form.advance_booking_days ?? ''}
              onChange={(e) => setField('advance_booking_days', e.target.value ? Number(e.target.value) : undefined)}
              className="w-full"
              placeholder="Leave blank to use system default"
            />
          </div>

          {/* Owner department */}
          <div>
            <label className="block text-xs font-medium text-fg-secondary mb-1">Owner Department</label>
            <Input
              value={form.owner_department as string ?? ''}
              onChange={(e) => setField('owner_department', e.target.value)}
              className="w-full"
              placeholder="e.g. Facilities"
            />
          </div>

          {/* Notes */}
          <div>
            <label className="block text-xs font-medium text-fg-secondary mb-1">Notes</label>
            <Textarea
              rows={2}
              value={form.notes as string ?? ''}
              onChange={(e) => setField('notes', e.target.value)}
              className="w-full resize-none"
              placeholder="Optional notes visible to admins"
            />
          </div>

          {/* Image upload — file-api */}
          <div>
            <label className="block text-xs font-medium text-fg-secondary mb-1">Room Images</label>

            {/* Thumbnail grid with per-image remove */}
            {(form.image_file_ids ?? []).length > 0 && (
              <div className="flex flex-wrap gap-2 mb-2">
                {(form.image_file_ids ?? []).map((fid) => (
                  <div key={fid} className="relative group">
                    {localPreviews[fid] ? (
                      <img
                        src={localPreviews[fid]}
                        alt="Room image"
                        className="h-20 w-28 rounded-lg object-cover border border-line"
                      />
                    ) : room ? (
                      <AuthImage
                        roomId={room.id}
                        fileId={fid}
                        alt="Room image"
                        className="h-20 w-28 rounded-lg object-cover border border-line"
                      />
                    ) : null}
                    <Button variant="danger" size="icon-xs"
                      type="button"
                      onClick={() => removeImage(fid)}
                      // Shows on hover, and on keyboard focus too (it was hover-only).
                      className="absolute right-1 top-1 hidden h-5 w-5 rounded-full shadow-xs group-hover:inline-flex group-focus-within:inline-flex"
                      title="Remove image"
                      aria-label="Remove image"
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  </div>
                ))}
              </div>
            )}

            {/* Upload button */}
            <FileInput
              ref={fileInputRef}
             
              accept="image/*"
              multiple
              className="sr-only"
              onChange={handleImageSelect}
              disabled={uploading || !FILE_API_BASE}
            />
            <Button
              type="button"
              variant="secondary"
              size="xs"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading || !FILE_API_BASE}
              loading={uploading} icon={<ImagePlus className="h-3.5 w-3.5" />}
            >
              {uploading ? 'Uploading…' : 'Add Images'}
            </Button>

            {!FILE_API_BASE && (
              <p className="mt-1 text-xs text-fg-muted">
                Image upload requires VITE_FILE_API_URL to be configured.
              </p>
            )}
            {uploadError && (
              <div className="mt-1 flex items-center gap-1.5 text-xs text-danger-fg">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                {uploadError}
              </div>
            )}
          </div>
        </form>
    </Modal>
  )

  return modal
}
