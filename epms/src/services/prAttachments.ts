import { api } from '@/lib/api'
import { attachmentFailure } from '@/lib/attachmentRequest'
import { useAuthStore } from '@/stores/auth.store'

export interface AttachmentMeta {
  id: string
  filename: string
  content_type: string
  file_size: number
  created_at: string
}

const base = () => (import.meta.env.VITE_API_URL as string | undefined) || '/api/v1'
const token = () => useAuthStore.getState().token

export const prAttachmentService = {
  list: (prId: string) =>
    api.get<AttachmentMeta[]>(`/pr/${prId}/attachments`),

  regeneratePdf: (prId: string) =>
    api.post<AttachmentMeta>(`/pr/${prId}/attachments/regenerate-pdf`),

  upload: async (prId: string, file: File): Promise<AttachmentMeta> => {
    const form = new FormData()
    form.append('file', file)
    const res = await fetch(`${base()}/pr/${prId}/attachments`, {
      method: 'POST',
      headers: token() ? { Authorization: `Bearer ${token()}` } : {},
      body: form,
    })
    if (!res.ok) throw await attachmentFailure(res, 'upload', file.name)
    return res.json()
  },

  download: async (prId: string, attId: string, filename: string): Promise<void> => {
    const res = await fetch(`${base()}/pr/${prId}/attachments/${attId}/download`, {
      headers: token() ? { Authorization: `Bearer ${token()}` } : {},
    })
    if (!res.ok) throw new Error(`Download failed: ${res.status}`)
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  },

  delete: async (prId: string, attId: string): Promise<void> => {
    const res = await fetch(`${base()}/pr/${prId}/attachments/${attId}`, {
      method: 'DELETE',
      headers: token() ? { Authorization: `Bearer ${token()}` } : {},
    })
    if (!res.ok) throw await attachmentFailure(res, 'delete')
  },
}
