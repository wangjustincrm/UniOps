import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import type { EmailChoices } from './emailKind'
import { TASK_NOBODY, taskKind, taskOf } from './taskKind'

const CHOICES: EmailChoices = {
  users: [{ value: 'u1', label: 'Sam Patel' }], roles: [{ value: '7', label: 'Contacts manager' }],
  record: [{ value: 'owner_id', label: 'Owner' }, { value: 'owner_id:managers', label: "Owner's managers" }],
  find: async () => [{ value: 'u1', label: 'Sam Patel' }], nameOf: () => undefined,
}
const kind = taskKind(CHOICES)

function Editor({ first = kind.first ?? {} }) {
  const [config, setConfig] = useState<Record<string, unknown>>(first)
  const Edit = kind.editor
  return <><Edit config={config} onChange={setConfig} /><output aria-label="config">{JSON.stringify(config)}</output></>
}
const shown = () => JSON.parse(screen.getByLabelText('config').textContent ?? '{}')

describe('Open a task', () => {
  it('says whom and by when, and refuses nobody', () => {
    expect(kind.describe({ ...kind.first, record: ['owner_id'], due_days: 3 })).toBe("for the record's owner, due in 3 days")
    expect(kind.describe({ ...kind.first, roles: [7], due_days: 0, urgent: true })).toBe('for everyone with the role Contacts manager, due today, urgent')
    expect(kind.describe({ ...kind.first, users: ['u1'] })).toBe('for Sam Patel')
    expect(kind.problem?.(kind.first ?? {})).toBe(TASK_NOBODY)
    expect(kind.problem?.({ ...kind.first, roles: [7] })).toBeNull()
  })

  it('keeps one assignee: choosing another kind of assignee clears the first', () => {
    render(<Editor first={{ ...kind.first, users: ['u1'] }} />)
    fireEvent.click(screen.getByRole('radio', { name: /Everyone with a role/ }))
    expect(screen.getByRole('radio', { name: /Everyone with a role/ })).toBeChecked()  // stays while the role is still to pick
    expect(taskOf(shown())).toMatchObject({ users: [], roles: [], record: [] })
  })

  it('offers the record\'s person, never their managers, and takes a due date in days', () => {
    render(<Editor />)
    expect(screen.getByRole('radio', { name: /A person from the record/ })).toBeInTheDocument()
    expect(screen.queryByText("Owner's managers")).toBeNull()
    fireEvent.change(screen.getByLabelText('Due in (days)'), { target: { value: '400' } })
    expect(shown().due_days).toBe(365)
    fireEvent.change(screen.getByLabelText('Due in (days)'), { target: { value: '' } })
    expect(shown().due_days).toBeNull()
  })
})
