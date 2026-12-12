/** A verified missing session can no longer own a send. A new draft gets
 * a unique key in the same profile. No attachment bytes are read here. */
import type { KeyValue } from '../core/kv'
import { createStore, type Store } from '../core/store'
import type { ChatTab } from '../panes/tabs'
import { isEmptyDraft } from './draft'
import { draftStorageKey, matchesDraft, type Drafts } from './drafts'

export interface RestoredDraftNotice {
  readonly visible: Store<boolean>
  undo(): boolean
}

const busy = (tab: ChatTab) => !!tab.buffer.unsaved.get() || tab.buffer.uploads.state.get().length > 0

export function carryUnsent(kv: KeyValue, drafts: Drafts, from: ChatTab, to: ChatTab) {
  if (
    from.profile !== to.profile ||
    from.route.kind !== 'session' ||
    to.route.kind !== 'new-chat' ||
    busy(from) ||
    busy(to)
  )
    return null
  const { draft, files } = from.buffer.state.get()
  const source = draftStorageKey(from.key)
  const target = draftStorageKey(to.key)
  const original = kv.get(source)
  const saved = drafts.read(from.key)
  if ((original !== null && !saved) || !matchesDraft(saved, draft, files) || kv.get(target) !== null)
    return null
  if (
    files.some((file, index) => {
      const receipt = saved?.files?.[index]
      return receipt?.name !== file.name || receipt.mime !== file.mime || receipt.size !== file.size
    })
  )
    return null
  if (isEmptyDraft(draft) && !files.length) return { finish: () => undefined, notice: null }

  // Copy first. Only clear the old key after the replacement tab is saved.
  drafts.write(to.key, draft, files)
  to.buffer.refresh(target)
  const shown = to.buffer.state.get()
  const copied = kv.get(target)
  let retired: string | null = null
  const visible = createStore(true)
  const notice = {
    visible,
    undo() {
      if (!visible.get()) return false
      if (
        busy(to) ||
        to.buffer.state.get() !== shown ||
        retired === null ||
        kv.get(source) !== retired ||
        kv.get(target) !== copied
      ) {
        visible.set(false)
        return false
      }
      drafts.write(from.key, draft, files)
      to.buffer.clear()
      visible.set(false)
      return true
    },
  }
  return {
    notice,
    cancel: () => {
      if (kv.get(target) === copied) kv.remove(target)
    },
    finish: () => {
      if (
        copied !== null &&
        kv.get(target) === copied &&
        kv.get(source) === original &&
        drafts.discardIfCurrent(from.key, draft, files)
      )
        retired = kv.get(source)
    },
  }
}
