/** Device-wide native video speed. Positions stay in this window and never
 * retain a media URL or its contents. */
import { refKey } from '../core/ids'
import type { KeyValue } from '../core/kv'
import { createStore } from '../core/store'
import type { LibraryItem } from './library'

const preference = 'hermes.desktop.videoPlaybackSpeed'
const valid = (rate: number) => Number.isFinite(rate) && rate >= 0.25 && rate <= 4

export const clipKey = (item: Pick<LibraryItem, 'chat' | 'source' | 'identity' | 'message' | 'cwd'>) =>
  JSON.stringify([refKey(item.chat), item.source, item.cwd, item.message, item.identity])

export const createVideoPlayback = (kv: KeyValue) => {
  const read = () => {
    const rate = Number(kv.get(preference))
    return valid(rate) ? rate : 1
  }
  const speed = createStore(read())
  kv.subscribe(key => {
    if (key === preference) speed.set(read())
  })
  const positions = new Map<string, { time: number; paused: boolean }>()
  return {
    speed,
    setSpeed: (rate: number) => {
      if (!valid(rate) || rate === speed.get()) return
      speed.set(rate)
      try {
        if (rate === 1) kv.remove(preference)
        else kv.set(preference, String(rate))
      } catch {
        // Even with storage full, the player keeps the selected rate.
      }
    },
    recall: (key: string) => positions.get(key),
    remember: (key: string, time: number, paused: boolean) => {
      positions.delete(key)
      if (!Number.isFinite(time) || time <= 0) return
      positions.set(key, { time, paused })
      if (positions.size > 24) {
        const oldest = positions.keys().next().value
        if (oldest !== undefined) positions.delete(oldest)
      }
    },
  }
}
