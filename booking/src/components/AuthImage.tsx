/**
 * AuthImage — renders a room image with Bearer-token authentication.
 *
 * Room images are read through booking-api, GET /api/v1/rooms/{room}/images/{file}
 * (ISS-0312: file-api no longer serves files to a user's own token; booking-api
 * checks the image belongs to the room and fetches it as a service).
 * Browsers do not send Authorization headers for <img src>, so this component
 * fetches the file with the token, creates a blob object URL, and feeds that
 * to a plain <img>. The object URL is revoked on unmount to avoid memory leaks.
 * Any fetch error (401, 404, network) causes the image to be hidden gracefully.
 */
import { useEffect, useRef, useState } from 'react'
import { getToken } from '@/lib/api'

// Same booking-api base the rest of the app uses (src/lib/api.ts).
const API_BASE = (import.meta.env.VITE_API_URL as string | undefined) || ''

interface AuthImageProps {
  /** The room the image belongs to */
  roomId: string
  /** The image's file id (one of the room's saved image_file_ids) */
  fileId: string
  alt?: string
  className?: string
}

export function AuthImage({ roomId, fileId, alt = '', className }: AuthImageProps) {
  const src = `${API_BASE}/api/v1/rooms/${roomId}/images/${fileId}`
  const [objectUrl, setObjectUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const prevUrl = useRef<string | null>(null)

  useEffect(() => {
    let cancelled = false

    async function load() {
      setFailed(false)
      const token = getToken()
      try {
        const resp = await fetch(src, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        })
        if (!resp.ok) {
          if (!cancelled) setFailed(true)
          return
        }
        const blob = await resp.blob()
        if (cancelled) return
        const url = URL.createObjectURL(blob)
        prevUrl.current = url
        setObjectUrl(url)
      } catch {
        if (!cancelled) setFailed(true)
      }
    }

    load()

    return () => {
      cancelled = true
      if (prevUrl.current) {
        URL.revokeObjectURL(prevUrl.current)
        prevUrl.current = null
      }
    }
  }, [src])

  if (failed || !objectUrl) return null

  return <img src={objectUrl} alt={alt} className={className} />
}
