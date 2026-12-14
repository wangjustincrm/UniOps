import { describe, expect, it } from 'vitest'
import { attachmentFailure } from './attachmentRequest'

const res = (status: number, body?: unknown) =>
  new Response(body === undefined ? 'oops' : JSON.stringify(body), { status })

describe('attachmentFailure (ISS-0410, E4)', () => {
  it("gives the server's reason with the file name", async () => {
    expect((await attachmentFailure(res(415, { detail: "Unsupported file type 'application/x-msdownload'" }), 'upload', 'tool.exe')).message)
      .toBe(`"tool.exe" could not be uploaded: Unsupported file type 'application/x-msdownload'`)
  })
  it('says it in words when the server gave no reason', async () => {
    expect((await attachmentFailure(res(413), 'upload')).message).toBe('The file could not be uploaded: the file is too large.')
    expect((await attachmentFailure(res(500), 'delete')).message)
      .toBe('The file could not be deleted: the server could not complete the request. Please try again.')
  })
  it('reads the reason of a refused delete', async () => {
    expect((await attachmentFailure(res(409, { detail: 'The approved PR PDF cannot be removed.' }), 'delete')).message)
      .toBe('The file could not be deleted: The approved PR PDF cannot be removed.')
  })
})
