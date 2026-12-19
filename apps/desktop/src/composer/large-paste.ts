/**
 * A plain-text paste longer than 3,000 characters becomes a `.txt` attachment instead of text in
 * the composer (main's large-paste.ts, 22e3888543): the instruction a person types stays in the
 * box and the pasted material rides along as a file. Main writes it under the profile's
 * `composer-pastes` folder through the main process; here it is uploaded like any pasted file
 * (`attachments.put`), named as main names it, so it reads "Pasted content (12.3 KB)" wherever a
 * file's name shows (main e98be8a328).
 */

/** Characters beyond which a plain-text paste becomes an attachment. */
export const LARGE_PASTE_ATTACHMENT_THRESHOLD = 3_000

export const isLargePaste = (text: string): boolean => text.length > LARGE_PASTE_ATTACHMENT_THRESHOLD

/** Main's name for a saved paste: `pasted_content_<ISO stamp>_<6 hex>.txt`. */
export const pastedContentName = (now: Date, hex: string): string =>
  `pasted_content_${now.toISOString().replace(/[:.]/g, '-').replace('T', '_').replace('Z', '')}_${hex}.txt`

// Staging may append `-N` to the name; anything else is a real file.
const PASTED_CONTENT = /(?:^|[\\/])pasted_content_[\w-]+\.txt$/

/** True for a large paste's file, whose label reads "Pasted content" instead of its name. */
export const isPastedContent = (name: string): boolean => PASTED_CONTENT.test(name)

/** The size of `bytes` as main's chip shows it. */
export const pasteSizeLabel = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
