// The tests' help ids. A module declares its own the same way (Sales: features/help/statusHelp.tsx); the base declares none.
declare module '@/platform-ui/help/types' {
  interface HelpRegistry {
    [status: `status:${string}`]: true
    [page: `page:${string}`]: true
    [term: `term:${string}`]: true
  }
}
export {}
