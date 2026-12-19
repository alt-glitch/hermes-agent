/**
 * Against a remote backend the browser loads an agent's localhost through a forward on this machine
 * (`browser.reach`: `http://localhost:3000/` becomes `http://127.0.0.1:<local>/`). The page's address
 * stays the one asked for: the forwarded one means nothing after a relaunch, a lease expiry or a
 * connection switch, and reaching it again would forward that local port on the host.
 */

/** Forwarded origin -> the origin it stands for, for one view. */
export type Forwards = Map<string, string>

const originOf = (url: string): string | null => {
  try {
    const { origin } = new URL(url)
    return origin === 'null' ? null : origin
  } catch {
    return null
  }
}

/** Remember that `target` is what `asked` was loaded as. */
export const remember = (forwards: Forwards, asked: string, target: string): void => {
  const from = originOf(target)
  const to = originOf(asked)
  if (from !== null && to !== null && from !== to) forwards.set(from, to)
}

/** `address` as the person asked for it: a forwarded origin back to the one it stands for. */
export const asAsked = (forwards: Forwards, address: string): string => {
  const origin = originOf(address)
  const asked = origin === null ? undefined : forwards.get(origin)
  return asked === undefined || origin === null ? address : asked + address.slice(origin.length)
}
