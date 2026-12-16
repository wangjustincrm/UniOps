import { Link } from 'react-router-dom'
import { AutoGrid } from '../primitives/Layout'
import { useShellNav } from './AppShell'

/** The pages this person may open, as cards (a home page's "where you can go"; UX round 4 M1): the menu's own entries,
 *  so it never offers a page the menu hides; one held elsewhere (a network zone) is shown with why, not followed. */
export function NavCards({ exclude = [], label = 'Where you can go' }: { exclude?: string[]; label?: string }) {
  const pages = useShellNav().filter((p) => !exclude.includes(p.href))
  if (!pages.length) return null
  return (
    <nav aria-label={label}>
      <AutoGrid min="12rem" gap={3}>
        {pages.map((p) => p.disabledReason ? (
          <div key={p.href} className="rounded-lg border border-neutral-200 bg-white p-4 text-sm">
            <span className="font-medium text-neutral-700">{p.label}</span>
            <span className="mt-1 block text-xs text-neutral-600">{p.disabledReason}</span>
          </div>
        ) : (
          <Link key={p.href} to={p.href}
            className="rounded-lg border border-neutral-200 bg-white p-4 text-sm font-medium text-primary-700 hover:border-primary-300 hover:bg-primary-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600">
            {p.label}
            {p.section && <span className="mt-1 block text-xs font-normal text-neutral-600">{p.section}</span>}
          </Link>
        ))}
      </AutoGrid>
    </nav>
  )
}
