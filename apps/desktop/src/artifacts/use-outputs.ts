import { useEffect } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { shownStatus } from '../transcript/view'
import { available, type LibraryItem } from './library'

export const useOutputs = (live: LiveSession, profile: string) => {
  const { workspace } = useServices()
  const outputs = workspace.library.chat(live, profile)
  const state = useStore(outputs.state)
  const last = useStore(live.transcript, value =>
    shownStatus(value).running ? null : (value.runs.at(-1)?.ids.at(-1) ?? ''),
  )
  useEffect(() => outputs.observe(last), [outputs, last])
  return { state, retry: outputs.retry }
}

/** Drop mounted previews with their owning gateway. A later connection
 * must read a fresh copy before rendering any bytes. */
export const useAvailable = (item: LibraryItem | undefined) => {
  const { backends } = useServices()
  const online = useStore(
    item ? backends.attached(item.reader ?? item.chat.owner.profile) : backends.connected,
  )
  return item !== undefined && available(item, backends, online)
}
