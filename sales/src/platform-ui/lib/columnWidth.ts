// A column's width a person set by resizing it (user 2026-11-30), in px of its content: never narrower than MIN_WIDTH
// (room for a few letters of its name and its marks) nor wider than MAX_WIDTH — the server's limits for a saved view.
export const MIN_WIDTH = 60
export const MAX_WIDTH = 1200

export const clampWidth = (px: number): number => Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(px)))
