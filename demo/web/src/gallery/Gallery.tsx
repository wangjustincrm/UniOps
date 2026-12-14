import { Stack, Text } from '@uniops/base-ui'
import { SECTIONS } from './sections'

/** The base UI, every component live in one page: what an application builds its pages from, and how it looks. */
export function Gallery() {
  return (
    <div className="mx-auto flex max-w-7xl gap-6 px-4 py-6">
      <nav aria-label="Gallery sections" className="sticky top-4 hidden h-fit w-48 shrink-0 md:block">
        <ul className="space-y-1 text-sm">
          {SECTIONS.map((s) => (
            <li key={s.id}><a className="block rounded px-2 py-1 text-neutral-700 hover:bg-neutral-100" href={`#${s.id}`}>{s.title}</a></li>
          ))}
        </ul>
      </nav>
      <main className="min-w-0 flex-1">
        <Stack gap={6}>
          <Stack gap={1}>
            <h1 className="text-xl font-semibold">Base UI components</h1>
            <Text tone="muted">Every component of @uniops/base-ui, live. Pages are built only from these.</Text>
          </Stack>
          {SECTIONS.map(({ id, title, intro, shows, Demo }) => (
            <section key={id} id={id} className="g-section scroll-mt-4" aria-labelledby={`${id}-title`}>
              <Stack gap={3}>
                <Stack gap={1}>
                  <h2 id={`${id}-title`} className="text-lg font-semibold">{title}</h2>
                  <Text tone="muted" size="sm">{intro}</Text>
                  {shows.length > 0 && <Text size="xs" tone="faint" className="font-mono">{shows.join(' · ')}</Text>}
                </Stack>
                <Demo />
              </Stack>
            </section>
          ))}
        </Stack>
      </main>
    </div>
  )
}
