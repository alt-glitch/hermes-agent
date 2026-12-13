/** A push can arrive before a check's reply (especially a background
 * download). Preserve the most recent progress reported by main. */
import type { Bridge, UpdateStatus } from '@hermes/desktop-ipc'
import { createStore } from '../core/store'
import type { Translator } from '../i18n/load'

export const createUpdates = (bridge: Bridge) => {
  const open = createStore(false)
  const status = createStore<UpdateStatus | null>(null)
  const pending = createStore<'check' | 'apply' | null>(null)
  let version = 0
  const accept = (next: UpdateStatus) => {
    version++
    status.set(next)
  }
  bridge.on('updates.changed', accept)
  const run = async (action: 'status' | 'apply' | 'check') => {
    if (pending.get() !== null) return
    if (action !== 'status') pending.set(action)
    const request = ++version
    try {
      const next =
        action === 'check'
          ? await bridge.invoke('updates.check', { force: true })
          : action === 'apply'
            ? await bridge.invoke('updates.apply')
            : await bridge.invoke('updates.status')
      if (request === version) accept(next)
    } catch (reason) {
      if (request === version)
        accept({
          state: 'failed',
          current: bridge.boot.version,
          code: action === 'apply' ? 'apply-failed' : 'check-failed',
          message: String(reason),
        })
    } finally {
      if (action !== 'status') pending.set(null)
    }
  }
  void run('status')
  return {
    open,
    status,
    pending,
    check: () => run('check'),
    apply: () => {
      const current = status.get()
      if (current?.state === 'ready' || current?.state === 'available') return run('apply')
      return Promise.resolve()
    },
  }
}

export type Updates = ReturnType<typeof createUpdates>

/** main's update-status.tsx: "Tap Check now" only while there is no status at all; a known status
 * with nothing to install is "You're running the latest version", checked or not. */
export const updateLine = (status: UpdateStatus | null, t: Translator): string => {
  if (!status) return t.t('updates.tapCheck')
  switch (status.state) {
    case 'checking':
      return t.t('updates.checking')
    case 'unsupported':
      return t.t('updates.unsupportedMessage')
    case 'idle':
      return t.t('updates.latestBody')
    case 'available':
      return t.t('updates.releaseAvailable', { tag: status.next })
    case 'downloading':
      return t.t('updates.updatePreparingBackground')
    case 'ready':
      return t.t('updates.updateStagedReady')
    case 'failed':
      return t.t(status.code === 'check-failed' ? 'updates.checkFailedTitle' : 'updates.stages.error')
  }
}
