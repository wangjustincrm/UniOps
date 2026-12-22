import type { HelpEntry } from '../help'

// The task pages' own help, written with the pages; an app gives it to its HelpProvider beside PLATFORM_HELP.

declare module '../help/types' {
  interface HelpRegistry {
    [page: `tasks.${string}`]: true
  }
}

export const TASK_HELP: Record<string, HelpEntry> = {
  'tasks.mine': {
    title: 'My tasks',
    body: 'What you are asked to do: tasks given to you, and to a role you hold (anyone with the role may do it). They come from a problem with a record you look after, or from a notification rule. Overdue first, then today, this week, later. The number beside My tasks in the menu counts only your own overdue and due-today tasks.',
    tasks: ['Do a task, then mark it Done (only where it says Done)', 'Open the record a task is about (its name is a link)',
      'See what closed in the last 30 days (Recently closed)'],
    about: { title: 'Tasks that close by themselves', text: 'Some tasks have no Done: they close when the problem is fixed, and each says how ("Closes by itself when the contact has an owner"). Marking them done would not fix the problem. If a task is not a problem at all, ask whoever manages tasks to dismiss it.' },
  },
  'tasks.all': {
    title: 'All tasks',
    body: 'Everyone\'s tasks, as your data access allows. Who manages tasks can give one to another person or role, change its due date, or dismiss it with a reason.',
    tasks: ['Find tasks nobody can act on (the view Assigned to an inactive person), and give them to someone (Reassign)',
      'Find what is late (the view Overdue)', 'Dismiss a task that is not a problem (a reason is required)', 'See who changed a task (open it, History)'],
  },
}
