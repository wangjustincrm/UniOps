import { ATTACHMENT_RULE, partitionUploads } from '@/lib/uploadLimits'

// Confirm Service Completion → Supporting Documents (ISS-0385). The files used
// to be listed and then dropped; they are now uploaded as the GR's own
// attachments before the confirmation is sent.

export interface PendingFile {
  key: string
  file: File
  /** Set once the File Server has it, so a retry does not upload it twice. */
  uploaded: boolean
}

let seq = 0

/** Adds the files the attachment rule allows; the others are named in `problems`. */
export function addPendingFiles(
  current: PendingFile[], files: File[],
): { files: PendingFile[]; problems: string[] } {
  const { ok, problems } = partitionUploads(files, ATTACHMENT_RULE)
  return {
    files: [...current, ...ok.map((file) => ({ key: `f${++seq}`, file, uploaded: false }))],
    problems,
  }
}

/**
 * Uploads every file not yet uploaded, one after the other, marking each as it
 * succeeds. Stops at the first failure and returns the message for the page;
 * null when all are uploaded.
 */
export async function uploadPendingFiles(
  files: PendingFile[],
  upload: (file: File) => Promise<unknown>,
  onUploaded: (key: string) => void,
): Promise<string | null> {
  for (const f of files) {
    if (f.uploaded) continue
    try {
      await upload(f.file)
    } catch (err) {
      const why = err instanceof Error && err.message ? ` (${err.message})` : ''
      return `"${f.file.name}" could not be uploaded${why}, so the service was not confirmed yet. `
        + 'Try again, or remove the file.'
    }
    f.uploaded = true
    onUploaded(f.key)
  }
  return null
}
