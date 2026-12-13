/**
 * One plain sentence for why a local backend would not start. Main reports what it saw (an exit
 * code, a timeout, a traceback tail); a person needs the cause, with the raw text one click away.
 */

import type { BackendFailure } from '@hermes/desktop-ipc'

import type { MessageKey } from '../i18n/types'

export type Cause = 'diskFull' | 'permission' | 'portInUse' | 'installMissing' | 'timedOut' | 'exitedEarly'

/** The specific causes come first: an exit or timeout message often carries one of them too. */
const SIGNS: readonly (readonly [Cause, RegExp])[] = [
  ['diskFull', /no space left|disk (?:is )?full|ENOSPC/i],
  ['permission', /permission denied|EACCES|EPERM|EROFS|read-only file system|operation not permitted/i],
  ['portInUse', /address already in use|EADDRINUSE|port \S+ (?:is )?(?:already )?in use/i],
  [
    'installMissing',
    /missing or (?:incomplete|damaged)|installation is missing|no module named|ModuleNotFoundError/i,
  ],
  ['timedOut', /timed? ?out|took too long/i],
  ['exitedEarly', /exited|Traceback \(most recent call last\)/i],
]

export const causeOf = (failure: BackendFailure): Cause | null => {
  if (failure.kind === 'disk-full') return 'diskFull'
  if (failure.kind === 'timeout') return 'timedOut'
  return SIGNS.find(([, sign]) => sign.test(failure.message))?.[0] ?? null
}

export const CAUSE_KEYS: Readonly<Record<Cause, MessageKey>> = {
  diskFull: 'boot.causes.diskFull',
  permission: 'boot.causes.permission',
  portInUse: 'boot.causes.portInUse',
  installMissing: 'boot.causes.installMissing',
  timedOut: 'boot.causes.timedOut',
  exitedEarly: 'boot.causes.exitedEarly',
}

/** The headline and, when it says more, the raw text for "Details". */
export const explain = (
  failure: BackendFailure,
  say: (key: MessageKey) => string,
): { readonly headline: string; readonly detail: string | null } => {
  const raw = failure.message.trim()
  const cause = causeOf(failure)
  if (cause !== null) return { headline: say(CAUSE_KEYS[cause]), detail: raw === '' ? null : raw }
  const first = raw.split('\n')[0]?.trim() ?? ''
  return { headline: first, detail: first === raw ? null : raw }
}

/** Failures of a remote or saved connection, which local recovery (Repair) cannot fix. */
export const isRemote = (failure: BackendFailure): boolean =>
  failure.kind === 'unreachable' ||
  failure.kind === 'unauthorized' ||
  failure.kind === 'reauth' ||
  failure.kind === 'cloud-down' ||
  failure.kind === 'host-key-changed' ||
  failure.kind === 'host-not-installed' ||
  failure.kind === 'ssh-auth' ||
  failure.kind === 'ssh-client'
