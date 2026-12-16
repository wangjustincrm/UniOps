// Transportation & Accommodation tick-boxes of a Travel Application (OA.md
// §3.1): stored key → name on screen.
export const TRAVEL_MODES = [
  ['airplane', 'Airplane'], ['train', 'Train'], ['ship', 'Ship'], ['car', 'Car'],
  ['accommodation', 'Accommodation'], ['meal', 'Meal'], ['other', 'Other'],
] as const

export function travelModeLabel(key: string): string {
  return TRAVEL_MODES.find(([k]) => k === key)?.[1] ?? key
}
