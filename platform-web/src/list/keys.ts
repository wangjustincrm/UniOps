// Query keys (FE §4.2.3). The cache is cleared whole on an actor change (session.tsx), so keys need no actor part.
export const recordKeys = {
  all: (rt: string) => [rt] as const,
  lists: (rt: string) => [rt, 'list'] as const,
  list: (rt: string, query: unknown) => [rt, 'list', query] as const,
  get: (rt: string, id: string) => [rt, 'get', id] as const,
}
