// What a caught error says, without assuming what was thrown (`catch (error)` is `unknown`).

/** The message of a thrown `Error`, or the thrown value as text. */
export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** What was thrown, as an `Error` (a value that is not one becomes one with its text). */
export function asError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error))
}

/** The `code` of a Node system error (`ENOENT`, `EEXIST`, ...), or null for anything else. */
export function errnoCode(error: unknown): string | null {
  if (!(error instanceof Error) || !('code' in error)) return null
  return typeof error.code === 'string' ? error.code : null
}
