/** Electron wraps a rejected invocation with a transport and channel label.
 * A local Git failure should not tell the user a remote method was called. */
export const gitError = (reason: unknown): string => {
  const message = reason instanceof Error ? reason.message : String(reason)
  return message.replace(/^Error invoking remote method 'hermes:git\.\w+': (?:\w*Error: )?/, '')
}
