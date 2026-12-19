/**
 * Open a link outside the app; a refusal or a failure says so, never silently does nothing (main's
 * external-open-failed dialog): the address is shown with a Copy link action, and a local path
 * (`/…`, `~/…`, `C:\…`, `\\server\…`, `file:`) that could not be opened gets main's "File not
 * found" wording, since main answers false for one only when nothing is there to open.
 */

import type { Translator } from '../i18n/load'
import type { ToastInput } from '../notify/toasts'
import type { Services } from './services'

const LOCAL = /^(?:\/(?!\/)|\/\/\/|~\/|[a-zA-Z]:[\\/]|\\\\|file:)/i

export const isLocalLink = (url: string): boolean => LOCAL.test(url.trim())

/** The notice for a link that did not open; `copy` puts the address on the clipboard. */
export const openFailure = (url: string, t: Translator, copy: () => void): ToastInput => {
  const missing = isLocalLink(url)
  return {
    id: 'external-open-failed',
    kind: 'error',
    title: t.t(missing ? 'externalOpenFailed.missing.title' : 'externalOpenFailed.title'),
    message: `${t.t(missing ? 'externalOpenFailed.missing.message' : 'externalOpenFailed.message')}\n${url}`,
    action: { label: t.t('externalOpenFailed.copyUrl'), run: copy },
  }
}

export const openLink = (
  { bridge, toasts, t }: Pick<Services, 'bridge' | 'toasts' | 't'>,
  url: string,
): void => {
  const failed = (): void => {
    toasts.show(openFailure(url, t, () => bridge.send('clipboard.writeText', { text: url })))
  }
  void bridge.invoke('shell.openExternal', { url }).then(opened => opened || failed(), failed)
}
