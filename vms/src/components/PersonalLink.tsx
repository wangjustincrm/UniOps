/** A visitor's personal QR code page (/my-visit/<token>, no login), as the
 *  Host sees it on the visit and the invitation: open it (to show the QR
 *  code) or copy the link (to send it again). */
import { useState } from 'react'
import { Copy, ExternalLink } from 'lucide-react'
import { Button } from '@uniops/shell'

export function PersonalLink({ url, compact = false }: { url: string; compact?: boolean }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // No clipboard (plain HTTP): show the link so it can be copied by hand.
      window.prompt('Copy the visitor\'s personal link:', url)
    }
  }
  return (
    <span className="inline-flex items-center gap-1.5">
      <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs text-primary-700 hover:underline">
        <ExternalLink className="h-3 w-3" />{compact ? 'QR code' : 'Show QR code'}
      </a>
      <Button variant="subtle" size="xs" type="button" onClick={copy} icon={<Copy className="h-3 w-3" />}>
        {copied ? 'Copied' : 'Copy link'}
      </Button>
    </span>
  )
}
