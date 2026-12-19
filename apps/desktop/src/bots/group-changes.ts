/** main's `groups.changed` on the page of one group: the gateway names the groups whose log, pending turns or live
 * activity moved, and this page reads its group again at once. While the gateway pushes, the page's own poll is only
 * a backstop (main: 15 s idle, 2 s while a turn runs). */
import { useEffect, useState } from 'react'

import type { Backends } from '../app/backends'

/** Coalesce a burst of changes (an answer, then the group's next turn) into one read. */
const SETTLE_MS = 50

export const useGroupChanges = (backends: Backends, room: string, reload: () => void): boolean => {
  const [pushed, setPushed] = useState(false)
  useEffect(() => {
    let stopped = false
    let release: (() => void) | undefined
    let soon: number | undefined
    const follow = async () => {
      try {
        const client = await backends.client()
        const off = await client.follow(null, event => {
          if (event.kind !== 'groups.changed' || (event.room_ids && !event.room_ids.includes(room))) return
          window.clearTimeout(soon)
          soon = window.setTimeout(reload, SETTLE_MS)
        })
        if (stopped) off()
        else {
          release = off
          setPushed(true)
        }
      } catch {
        if (!stopped) setPushed(false)
      }
    }
    void follow()
    return () => {
      stopped = true
      window.clearTimeout(soon)
      release?.()
      setPushed(false)
    }
  }, [backends, room, reload])
  return pushed
}

/** How long the page waits before reading its group again by itself. */
export const pollDelay = (pushed: boolean, busy: boolean) =>
  busy ? (pushed ? 2000 : 450) : pushed ? 15000 : 3000
