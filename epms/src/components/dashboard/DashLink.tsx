import { ArrowRight } from 'lucide-react'
import { Link, type LinkProps } from 'react-router-dom'
import { cn } from '@/lib/utils'

/** The text link of the role dashboards ("Review", "Process", "View all" …):
 *  one colour and size, with an arrow icon. Each role keeps its own word
 *  (ISS-0441). */
export function DashLink({ className, children, ...props }: LinkProps) {
  return (
    <Link className={cn('inline-flex items-center gap-1 whitespace-nowrap text-xs text-accent-fg hover:underline', className)} {...props}>
      {children}
      <ArrowRight aria-hidden className="h-3.5 w-3.5 shrink-0" />
    </Link>
  )
}
