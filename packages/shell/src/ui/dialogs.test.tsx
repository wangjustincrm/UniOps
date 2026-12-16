import { act, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { ActionMessage, ActionMessages, useActionMessages, useConfirmDialog, useNoticeDialog } from './dialogs'

// ISS-0339: every module asks and tells in the page, never with the browser's
// confirm() / alert() / prompt().

beforeEach(() => {
  vi.spyOn(window, 'confirm').mockImplementation(() => { throw new Error('window.confirm used') })
  vi.spyOn(window, 'alert').mockImplementation(() => { throw new Error('window.alert used') })
})
afterEach(() => vi.restoreAllMocks())

function AskHarness({ action }: { action: () => unknown }) {
  const dlg = useConfirmDialog()
  return (
    <>
      <button type="button" onClick={() => dlg.ask({ title: 'Delete zone', message: 'Delete zone “A”?', confirmLabel: 'Delete', onConfirm: action })}>
        open
      </button>
      {dlg.dialog}
    </>
  )
}

function ConfirmHarness() {
  const dlg = useConfirmDialog()
  const [answer, setAnswer] = useState('none')
  return (
    <>
      <button type="button" onClick={async () => setAnswer(String(await dlg.confirm({ title: 'Push', message: 'Push?', confirmLabel: 'Push', tone: 'primary' })))}>
        open
      </button>
      <p data-testid="answer">{answer}</p>
      {dlg.dialog}
    </>
  )
}

describe('useConfirmDialog', () => {
  it('ask: shows the question in the page and runs the action on confirm', async () => {
    const action = vi.fn()
    render(<AskHarness action={action} />)
    fireEvent.click(screen.getByText('open'))
    expect(screen.getByRole('dialog')).toHaveTextContent('Delete zone “A”?')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Delete' })) })
    expect(action).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('ask: Cancel does nothing', () => {
    const action = vi.fn()
    render(<AskHarness action={action} />)
    fireEvent.click(screen.getByText('open'))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(action).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('ask: a failed action stays in the dialog with its message', async () => {
    render(<AskHarness action={() => Promise.reject(new Error('Zone is in use'))} />)
    fireEvent.click(screen.getByText('open'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Delete' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Zone is in use')
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('confirm: answers true on confirm and false on cancel', async () => {
    render(<ConfirmHarness />)
    fireEvent.click(screen.getByText('open'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Push' })) })
    expect(screen.getByTestId('answer')).toHaveTextContent('true')

    fireEvent.click(screen.getByText('open'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Cancel' })) })
    expect(screen.getByTestId('answer')).toHaveTextContent('false')
  })

  it('its buttons never submit the form around them', async () => {
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault())
    function InForm() {
      const dlg = useConfirmDialog()
      return (
        <form onSubmit={onSubmit}>
          <button type="button" onClick={() => dlg.ask({ title: 'T', message: 'M', confirmLabel: 'Yes', onConfirm: () => {} })}>open</button>
          {dlg.dialog}
        </form>
      )
    }
    render(<InForm />)
    fireEvent.click(screen.getByText('open'))
    for (const b of screen.getAllByRole('button').filter((x) => x.closest('[role="dialog"]'))) {
      expect(b).toHaveAttribute('type', 'button')
    }
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Yes' })) })
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('a dialog opened right after confirm() answers stays open', async () => {
    // ConfirmDialog closes itself a moment after onConfirm; that close must not
    // shut the notice the caller has already opened in the same slot.
    const after = vi.fn()
    function Chain() {
      const dlg = useConfirmDialog()
      return (
        <>
          <button type="button" onClick={async () => {
            if (!(await dlg.confirm({ title: 'Post', message: 'Post it?', confirmLabel: 'Post', tone: 'primary' }))) return
            await dlg.notify({ title: 'Posted', message: 'Posted with 1 warning' })
            after()
          }}>open</button>
          {dlg.dialog}
        </>
      )
    }
    render(<Chain />)
    fireEvent.click(screen.getByText('open'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Post' })) })
    expect(screen.getByRole('dialog')).toHaveTextContent('Posted with 1 warning')
    expect(after).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'OK' })) })
    expect(after).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('Cancel after a chained dialog still answers false once', async () => {
    const answers: boolean[] = []
    function Twice() {
      const dlg = useConfirmDialog()
      return (
        <>
          <button type="button" onClick={async () => {
            answers.push(await dlg.confirm({ title: 'A', message: 'First?', confirmLabel: 'Go' }))
            answers.push(await dlg.confirm({ title: 'B', message: 'Second?', confirmLabel: 'Go' }))
          }}>open</button>
          {dlg.dialog}
        </>
      )
    }
    render(<Twice />)
    fireEvent.click(screen.getByText('open'))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Go' })) })
    expect(screen.getByRole('dialog')).toHaveTextContent('Second?')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Cancel' })) })
    expect(answers).toEqual([true, false])
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('useNoticeDialog', () => {
  it('waits for OK before the flow goes on', async () => {
    const after = vi.fn()
    function Harness() {
      const notice = useNoticeDialog()
      return (
        <>
          <button type="button" onClick={async () => { await notice.show({ title: 'Claim saved', message: '1 receipt could not be attached' }); after() }}>save</button>
          {notice.dialog}
        </>
      )
    }
    render(<Harness />)
    fireEvent.click(screen.getByText('save'))
    expect(screen.getByRole('dialog')).toHaveTextContent('1 receipt could not be attached')
    expect(after).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'OK' })) })
    expect(after).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})

describe('ActionMessage', () => {
  it('shows the message with a dismiss button', () => {
    const onDismiss = vi.fn()
    render(<ActionMessage onDismiss={onDismiss}>Could not export</ActionMessage>)
    expect(screen.getByText('Could not export')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(onDismiss).toHaveBeenCalled()
  })
})

// ISS-0350 point 10 / UI-MSG-001: a result stays on the page until closed.
describe('useActionMessages', () => {
  function Area({ onRecalc }: { onRecalc?: () => void }) {
    const msgs = useActionMessages()
    return (
      <div>
        <button type="button" onClick={() => msgs.success('Saved.')}>save</button>
        <button type="button" onClick={() => msgs.error('Could not save.')}>fail</button>
        <button type="button" onClick={() => msgs.success(`Row ${msgs.messages.length + 1}`)}>row</button>
        <button type="button" onClick={() => msgs.success('Week saved.', { label: 'Recalculate now', onClick: onRecalc ?? (() => {}) })}>week</button>
        <button type="button" onClick={() => msgs.success('W33 marked.', undefined, 'week:33')}>mark</button>
        <button type="button" onClick={() => msgs.success('W33 unmarked.', undefined, 'week:33')}>unmark</button>
        <button type="button" onClick={() => msgs.success('W34 marked.', undefined, 'week:34')}>mark34</button>
        <ActionMessages {...msgs.props} />
      </div>
    )
  }

  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('keeps a success and an error until the user closes them', () => {
    render(<Area />)
    fireEvent.click(screen.getByText('save'))
    fireEvent.click(screen.getByText('fail'))
    act(() => { vi.advanceTimersByTime(60_000) })
    expect(screen.getByText('Saved.')).toBeInTheDocument()
    expect(screen.getByText('Could not save.')).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: 'Dismiss' })[0])
    expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
    expect(screen.getByText('Could not save.')).toBeInTheDocument()
  })

  it('shows the same text once and keeps only the newest three', () => {
    render(<Area />)
    fireEvent.click(screen.getByText('save'))
    fireEvent.click(screen.getByText('save'))
    expect(screen.getAllByText('Saved.')).toHaveLength(1)
    for (let i = 0; i < 4; i++) fireEvent.click(screen.getByText('row'))
    expect(screen.getAllByRole('button', { name: 'Dismiss' })).toHaveLength(3)
    expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  })

  it('replaces an older message on the same topic, keeps other topics', () => {
    render(<Area />)
    fireEvent.click(screen.getByText('mark'))
    fireEvent.click(screen.getByText('mark34'))
    fireEvent.click(screen.getByText('unmark'))
    expect(screen.queryByText('W33 marked.')).not.toBeInTheDocument()
    expect(screen.getByText('W33 unmarked.')).toBeInTheDocument()
    expect(screen.getByText('W34 marked.')).toBeInTheDocument()
  })

  it('runs the follow-up step and closes the message', () => {
    const onRecalc = vi.fn()
    render(<Area onRecalc={onRecalc} />)
    fireEvent.click(screen.getByText('week'))
    fireEvent.click(screen.getByRole('button', { name: 'Recalculate now' }))
    expect(onRecalc).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Week saved.')).not.toBeInTheDocument()
  })

  it('renders nothing while there is no result', () => {
    const { container } = render(<ActionMessages messages={[]} onDismiss={() => {}} />)
    expect(container).toBeEmptyDOMElement()
  })
})
