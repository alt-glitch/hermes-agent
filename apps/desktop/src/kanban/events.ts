import type { BoardCursor, BoardDelta, BoardNotice } from '@hermes/wire'

/** A reconnect keeps its cursor. Deselecting a board cancels the old reader before its
 * outstanding request can consume the next event for that board. */
export const createBoardReader = () => {
  const cursors = new Map<string, BoardCursor>()
  let active: object | undefined

  return (
    connection: string,
    profile: string,
    board: string,
    request: (cursor: BoardCursor | null) => Promise<BoardDelta>,
    changed: (notices: readonly BoardNotice[]) => void,
  ) => {
    const key = JSON.stringify([connection, profile, board])
    const token = {}
    active = token
    return {
      close() {
        if (active === token) active = undefined
      },
      async poll() {
        if (active !== token) return false
        const previous = cursors.get(key)
        const delta = await request(previous ?? null)
        if (active !== token || cursors.get(key) !== previous) return false
        const current = delta.cursor
        cursors.set(key, current)
        if (delta.changed) {
          const notices =
            previous?.instance === current.instance
              ? delta.notices.filter(item => item.id > previous.event && item.id <= current.event)
              : []
          changed(notices)
        }
        return delta.more
      },
    }
  }
}
