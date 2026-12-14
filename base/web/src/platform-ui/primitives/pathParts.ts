export const PATH_SEP = ' › '

/** The parts a path is shown with: all of them when there are `max` or fewer, else the first, "…", and the last
 *  `max - 2` (the root says which tree, the end says where). A part that is null (an ancestor the reader may not see)
 *  shows as "…". */
export function shortPath(parts: (string | null)[], max = 4): string[] {
  const named = parts.map((p) => p ?? '…')
  if (named.length <= max) return named
  return [named[0], '…', ...named.slice(named.length - (max - 2))]
}
