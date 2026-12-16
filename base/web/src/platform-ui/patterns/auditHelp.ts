import type { HelpEntry } from '../help'

// The audit log page's own help (audit-log note slice 3): written once here, with the page; an app gives it to its
// HelpProvider beside PLATFORM_HELP (a later layer overrides a text by id). Short: a panel is read on a phone.

declare module '../help/types' {
  interface HelpRegistry {
    [page: `audit.${string}`]: true
  }
}

export const AUDIT_HELP: Record<string, HelpEntry> = {
  'audit.changes': {
    title: 'Audit log: Changes',
    body: 'Every change to a record you may read: who made it, when and why. A row opens the change field by field. Sensitive values are masked; fields you may not see are left out and counted. The record\'s name is a link while you may open it.',
    tasks: ['See who changed a record, and when', 'Find the changes made through Login-as (the Login-as filter)',
      'Export the changes you see (Export CSV)'],
    about: { title: 'What you see here', text: 'Only the changes of records you can read now, unless you may view every change: that also shows deleted records and records outside your own. Export needs its own permission, gives the rows as you see them (never the values of a change), and every export is kept in the request log.' },
    buttons: ['Export CSV'],
  },
  'audit.requests': {
    title: 'Audit log: Requests',
    body: 'Every saved request and background job: who called what, from where (address and network zone), the outcome and how long it took. Writes and failures are kept; reading a page is not. A row opens its actions and the changes it made. Never exported.',
    tasks: ['Find failed requests (the Outcome filter)', 'See what was done through Login-as'],
  },
}
