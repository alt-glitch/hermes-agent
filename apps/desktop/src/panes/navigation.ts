/** A narrow window opens a temporary sheet. Resizing never edits its docked layout. */
import { combine, createStore, type Store } from '../core/store'

export type WindowSize = 'compact' | 'medium' | 'wide'
export const windowSize = (width: number): WindowSize =>
  width < 640 ? 'compact' : width < 1024 ? 'medium' : 'wide'

export const navigation = (docked: Store<boolean>) => {
  const viewport = createStore<WindowSize>(windowSize(globalThis.innerWidth ?? 1024))
  const sheet = createStore(false)
  viewport.subscribe(() => sheet.set(false))
  const visible = () => (viewport.get() === 'wide' ? docked : sheet)
  const chats: Store<boolean> = {
    get: () => visible().get(),
    set: value => visible().set(value),
    update: edit => visible().update(edit),
    subscribe: listener => {
      const stop = combine([sheet, docked]).subscribe(listener)
      const off = viewport.subscribe(listener)
      return () => {
        off()
        stop()
      }
    },
  }
  return { viewport, chats, sheet }
}
