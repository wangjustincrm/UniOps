import type { HelpEntry } from '../../help'

// The Notifications page's own help, written with the page; an app gives it to its HelpProvider beside PLATFORM_HELP.

declare module '../../help/types' {
  interface HelpRegistry {
    [page: `notifications.${string}`]: true
  }
}

export const NOTIFICATION_HELP: Record<string, HelpEntry> = {
  'notifications.rules': {
    title: 'Notification rules',
    body: 'Each rule says: when this happens, do these steps. A step checks the record (Then for what matches, Otherwise for the rest), e-mails someone, or opens a task for one person or role (where the application has My tasks). Several rules may name the same event; a person named more than once is told once. The mail goes out after the change is saved, never before.',
    tasks: ['Tell someone when something happens (New)', 'Tell different people about different records (open the rule, Steps: add a check)',
      'Ask someone to act on the record (Steps: add "Open a task"; one open task for each record and step)',
      'See which way a real record would go, and who would be told (Try: nothing is sent)', 'Check how a rule\'s mail looks (Send me a test: it goes only to you)',
      'Stop a rule (Deactivate; it is kept, with its history)'],
    about: { title: 'Who is told', text: 'Named users, everyone who holds a role at that moment, a person of the record and their managers, and external addresses. A deactivated person is left out. The mail says the same to everyone, whether or not they may open the record. External addresses are shown masked; the eye shows them to who may change rules.' },
  },
  'notifications.history': {
    title: 'Notification history',
    body: 'Every message a rule made, every task it opened (channel Task), and every time a rule had nobody to tell or give a task to. The outcome says whether the mail server took it, not whether it was read. One change to many records sends 20 mails for each rule, then one for the rest.',
    tasks: ['Find what was not sent, and why (the Not sent view)', 'See who was told about a record', 'Read the whole reason (open the row)'],
  },
}
