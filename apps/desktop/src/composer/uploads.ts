/** Stage files in selection order. A failed file keeps its place until
 * retried or removed. A dismissed upload can never publish late bytes. */
import { createStore } from '../core/store'

/** A failed screenshot cannot be retaken on retry after navigation. */
export class UploadSourceLost extends Error {}

interface Upload {
  readonly id: number
  readonly name: string
  readonly stage: (signal: AbortSignal) => Promise<() => void>
  readonly error?: string
  readonly retryable?: boolean
}

export const createUploads = () => {
  const state = createStore<readonly Upload[]>([])
  let serial = 0
  let active: AbortController | undefined

  const run = async (item: Upload) => {
    try {
      active = new AbortController()
      const publish = await item.stage(active.signal)
      if (state.get()[0] !== item) return
      active = undefined
      publish()
      remove(item)
    } catch (error) {
      const current = state.get()
      if (current[0] !== item) return
      active = undefined
      state.set([
        {
          ...item,
          error: error instanceof Error ? error.message : String(error),
          retryable: !(error instanceof UploadSourceLost),
        },
        ...current.slice(1),
      ])
    }
  }
  const remove = (item: Upload) => {
    const current = state.get()
    if (!current.includes(item)) return
    if (current[0] === item) {
      active?.abort()
      active = undefined
    }
    state.set(current.filter(other => other !== item))
    if (current[0] === item && current[1] && state.get()[0] === current[1]) void run(current[1])
  }
  const retry = (item: Upload) => {
    if (!item.retryable || state.get()[0] !== item) return
    const next = { id: item.id, name: item.name, stage: item.stage }
    state.set([next, ...state.get().slice(1)])
    void run(next)
  }
  const add = (name: string, stage: Upload['stage']) => {
    const item = { id: ++serial, name, stage }
    const current = state.get()
    state.set([...current, item])
    if (!current.length) void run(item)
  }
  return { state, add, retry, remove }
}
