import { describe, expect, it, vi } from 'vitest'
import { addPendingFiles, uploadPendingFiles } from './serviceGrFiles'

const file = (name: string, size = 10) => new File([new Uint8Array(size)], name)

describe('Confirm Service Completion supporting documents (ISS-0385)', () => {
  it('keeps allowed files and names the refused ones', () => {
    const { files, problems } = addPendingFiles([], [
      file('report.pdf'), file('tool.exe'), file('big.pdf', 26 * 1024 * 1024)])
    expect(files.map((f) => f.file.name)).toEqual(['report.pdf'])
    expect(problems).toHaveLength(2)
    expect(problems.join(' ')).toMatch(/tool\.exe/)
    expect(problems.join(' ')).toMatch(/big\.pdf/)
  })

  it('uploads each file once, also when the first try stopped half way', async () => {
    const { files } = addPendingFiles([], [file('a.pdf'), file('b.pdf')])
    const upload = vi.fn()
      .mockResolvedValueOnce({})
      .mockRejectedValueOnce(new Error('File exceeds 25 MB limit'))
      .mockResolvedValue({})
    const done: string[] = []
    const first = await uploadPendingFiles(files, upload, (k) => done.push(k))
    expect(first).toBe('"b.pdf" could not be uploaded (File exceeds 25 MB limit), so the service '
      + 'was not confirmed yet. Try again, or remove the file.')
    expect(await uploadPendingFiles(files, upload, (k) => done.push(k))).toBeNull()
    expect(upload.mock.calls.map(([f]) => (f as File).name)).toEqual(['a.pdf', 'b.pdf', 'b.pdf'])
    expect(done).toEqual(files.map((f) => f.key))
  })
})
