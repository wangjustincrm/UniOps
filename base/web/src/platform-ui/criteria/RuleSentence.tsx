import type { ElementType } from 'react'
import type { RuleFieldInfo } from '../identity/client'
import { notificationSentence, ruleSentence, type NotificationParts, type RuleParts } from './sentence'

/** "What this rule does" (a transition's or a notification's), in one plain sentence made from its parts (components.md §2): never hand-written. Beside an
 *  editor, `live` lets a screen reader hear the new sentence once the change settles. */
export function RuleSentence({ parts, fields = [], as: As = 'p', live = false, className }: {
  parts: RuleParts | NotificationParts; fields?: RuleFieldInfo[]; as?: ElementType; live?: boolean; className?: string
}) {
  return (
    <As className={className ?? 'text-sm text-neutral-700'} data-rule-sentence aria-live={live ? 'polite' : undefined}>
      {'happens' in parts ? notificationSentence(parts, fields) : ruleSentence(parts, fields)}
    </As>
  )
}
