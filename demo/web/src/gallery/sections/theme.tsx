import { AutoGrid, Stack, Text } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

const SCALES = ['primary', 'neutral', 'success', 'warning', 'danger', 'info'] as const
const STEPS = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900] as const

function Swatches() {
  return (
    <Stack gap={3}>
      {SCALES.map((scale) => (
        <Stack key={scale} gap={1}>
          <Text weight="medium">{scale}</Text>
          <div className="grid grid-cols-5 gap-1 sm:grid-cols-10">
            {STEPS.map((step) => (
              <div key={step} className="overflow-hidden rounded border border-neutral-200">
                <div className="h-10" style={{ background: `var(--color-${scale}-${step})` }} />
                <div className="px-1 py-0.5 font-mono text-[11px] text-neutral-600">{step}</div>
              </div>
            ))}
          </div>
        </Stack>
      ))}
    </Stack>
  )
}

function Typography() {
  return (
    <Stack gap={2}>
      <Text size="base" weight="semibold">Base semibold: a section or sheet title</Text>
      <Text weight="medium">Base medium: a label or a column header</Text>
      <Text>Base: body text in forms, lists and records</Text>
      <Text size="sm" tone="muted">Small muted: help under a field, a secondary line</Text>
      <Text size="xs" tone="muted">Extra small: counters, timestamps</Text>
      <Text nums>Tabular figures 1,234,567.89 · 0,000,001.00</Text>
      <span className="font-mono text-sm">Mono: codes, ids, file names (font-mono)</span>
    </Stack>
  )
}

function Tones() {
  const tones = ['default', 'strong', 'body', 'secondary', 'soft', 'muted', 'faint', 'primary', 'success', 'warning', 'danger', 'dangerStrong'] as const
  return (
    <AutoGrid min="10rem">
      {tones.map((t) => <Text key={t} tone={t}>tone="{t}"</Text>)}
    </AutoGrid>
  )
}

export const theme: GallerySection = {
  id: 'theme',
  title: 'Theme',
  intro: "The shell's design tokens every component draws with: colour scales, type, text tones. A page names a tone or a "
    + 'size, never a colour, so one change here restyles every application.',
  shows: [],
  Demo: () => (
    <Stack gap={4}>
      <Sample name="Colour scales" use="--color-<scale>-<step> from @uniops/shell/tokens.css">
        <Swatches />
      </Sample>
      <Sample name="Type" use="Text size / weight / nums; the shell font (Inter) and the mono font">
        <Typography />
      </Sample>
      <Sample name="Text tones" use="Text tone: the only way a page colours text">
        <Tones />
      </Sample>
    </Stack>
  ),
}
