import { AutoGrid, Stack, Text } from '@uniops/base-ui'
import type { GallerySection } from '../types'
import { Sample } from '../Sample'

const SCALES = ['primary', 'neutral', 'success', 'warning', 'danger', 'info'] as const
const STEPS = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900] as const
// Written out in full: Tailwind emits a colour (and its --color-* variable) only for a class name it finds in the source.
const SWATCH: Record<string, string[]> = {
  primary: ['bg-primary-50', 'bg-primary-100', 'bg-primary-200', 'bg-primary-300', 'bg-primary-400', 'bg-primary-500', 'bg-primary-600', 'bg-primary-700', 'bg-primary-800', 'bg-primary-900'],
  neutral: ['bg-neutral-50', 'bg-neutral-100', 'bg-neutral-200', 'bg-neutral-300', 'bg-neutral-400', 'bg-neutral-500', 'bg-neutral-600', 'bg-neutral-700', 'bg-neutral-800', 'bg-neutral-900'],
  success: ['bg-success-50', 'bg-success-100', 'bg-success-200', 'bg-success-300', 'bg-success-400', 'bg-success-500', 'bg-success-600', 'bg-success-700', 'bg-success-800', 'bg-success-900'],
  warning: ['bg-warning-50', 'bg-warning-100', 'bg-warning-200', 'bg-warning-300', 'bg-warning-400', 'bg-warning-500', 'bg-warning-600', 'bg-warning-700', 'bg-warning-800', 'bg-warning-900'],
  danger: ['bg-danger-50', 'bg-danger-100', 'bg-danger-200', 'bg-danger-300', 'bg-danger-400', 'bg-danger-500', 'bg-danger-600', 'bg-danger-700', 'bg-danger-800', 'bg-danger-900'],
  info: ['bg-info-50', 'bg-info-100', 'bg-info-200', 'bg-info-300', 'bg-info-400', 'bg-info-500', 'bg-info-600', 'bg-info-700', 'bg-info-800', 'bg-info-900'],
}

function Swatches() {
  return (
    <Stack gap={3}>
      {SCALES.map((scale) => (
        <Stack key={scale} gap={1}>
          <Text weight="medium">{scale}</Text>
          <div className="grid grid-cols-5 gap-1 sm:grid-cols-10">
            {STEPS.map((step, i) => (
              <div key={step} className="overflow-hidden rounded border border-neutral-200">
                <div className={`h-10 ${SWATCH[scale][i]}`} />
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
