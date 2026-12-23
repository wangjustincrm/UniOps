import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { TimeInput, normalizeTime } from './time-input'
import { FormField } from './form-field'

function Harness({ initial = '', onValue }: { initial?: string; onValue?: (v: string) => void }) {
  const [v, setV] = useState(initial)
  return (
    <FormField label="Start">
      <TimeInput value={v} onChange={(x) => { setV(x); onValue?.(x) }} />
    </FormField>
  )
}

describe('TimeInput (24-hour, ISS-0448)', () => {
  it('normalizeTime completes short entries', () => {
    expect(normalizeTime('9')).toBe('09:00')
    expect(normalizeTime('930')).toBe('09:30')
    expect(normalizeTime('0930')).toBe('09:30')
    expect(normalizeTime('9:5')).toBe('09:05')
    expect(normalizeTime('23:59')).toBe('23:59')
    expect(normalizeTime('24:00')).toBeNull()
    expect(normalizeTime('12:60')).toBeNull()
    expect(normalizeTime('ab')).toBeNull()
    expect(normalizeTime('')).toBe('')
  })

  it('shows HH:MM on the 24-hour clock, seconds dropped, label linked', () => {
    render(<Harness initial="17:30:00" />)
    const box = screen.getByLabelText('Start') as HTMLInputElement
    expect(box.type).toBe('text')
    expect(box.value).toBe('17:30')
  })

  it('typing digits adds the colon and reports a full time', () => {
    const onValue = vi.fn()
    render(<Harness onValue={onValue} />)
    const box = screen.getByLabelText('Start') as HTMLInputElement
    fireEvent.focus(box)
    fireEvent.change(box, { target: { value: '1415' } })
    expect(box.value).toBe('14:15')
    expect(onValue).toHaveBeenLastCalledWith('14:15')
  })

  it('typed key by key, 9-3-0 becomes 09:30 and 1-5-3-0 becomes 15:30', () => {
    const onValue = vi.fn()
    render(<Harness initial="08:00" onValue={onValue} />)
    const box = screen.getByLabelText('Start') as HTMLInputElement
    fireEvent.focus(box)
    for (const v of ['9', '93', '930']) fireEvent.change(box, { target: { value: v } })
    expect(box.value).toBe('930')
    fireEvent.blur(box)
    expect(box.value).toBe('09:30')
    expect(onValue).toHaveBeenLastCalledWith('09:30')
    fireEvent.focus(box)
    for (const v of ['1', '15', '153', '1530']) fireEvent.change(box, { target: { value: v } })
    expect(box.value).toBe('15:30')
    expect(onValue).toHaveBeenLastCalledWith('15:30')
  })

  it('a short entry is completed on blur; garbage goes back', () => {
    const onValue = vi.fn()
    render(<Harness initial="08:00" onValue={onValue} />)
    const box = screen.getByLabelText('Start') as HTMLInputElement
    fireEvent.focus(box)
    fireEvent.change(box, { target: { value: '9' } })
    fireEvent.blur(box)
    expect(box.value).toBe('09:00')
    expect(onValue).toHaveBeenLastCalledWith('09:00')
    fireEvent.focus(box)
    fireEvent.change(box, { target: { value: '99' } })
    fireEvent.blur(box)
    expect(box.value).toBe('09:00')
  })

  it('arrow keys step the hour or the minutes, wrapping at midnight', () => {
    render(<Harness initial="23:58" />)
    const box = screen.getByLabelText('Start') as HTMLInputElement
    box.setSelectionRange(4, 4)
    fireEvent.keyDown(box, { key: 'ArrowUp' })
    expect(box.value).toBe('23:59')
    box.setSelectionRange(1, 1)
    fireEvent.keyDown(box, { key: 'ArrowUp' })
    expect(box.value).toBe('00:59')
  })
})
