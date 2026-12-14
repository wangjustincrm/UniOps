import type { ReactNode } from 'react'
import { Stack, Text } from '@uniops/base-ui'

/** One sample inside a section: the component's name, one line on when to use it, and the live component. */
export function Sample({ name, use, children }: { name: string; use: string; children: ReactNode }) {
  return (
    <div className="rounded-md border border-neutral-200 bg-white p-4" data-sample={name}>
      <Stack gap={3}>
        <Stack gap={1}>
          <Text weight="semibold" className="font-mono">{name}</Text>
          <Text tone="muted" size="sm">{use}</Text>
        </Stack>
        <div>{children}</div>
      </Stack>
    </div>
  )
}
