import { useEffect } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { shownStatus } from '../transcript/view'
import type { Shelf } from './documents'
import { available, type LibraryItem } from './library'

const absent = { get: () => null, subscribe: () => () => undefined }

export const useOutputs = (live: LiveSession | null, profile: string) => {
  const { workspace } = useServices()
  const outputs = live && workspace.library.chat(live, profile)
  const state = useStore(outputs?.state ?? absent) ?? { status: 'idle', value: null }
  const last = useStore(live?.transcript ?? absent, value =>
    !value || shownStatus(value).running ? null : (value.runs.at(-1)?.ids.at(-1) ?? ''),
  )
  useEffect(() => outputs?.observe(last), [outputs, last])
  return { state, retry: outputs?.retry }
}

export interface ChatItemsProps {
  readonly profile: string
  readonly live: LiveSession | null
  readonly shelf: Shelf
}

export const useItems = ({ profile, live, shelf }: ChatItemsProps) => {
  const { workspace, backends } = useServices()
  const { state: stored, retry } = useOutputs(live, profile)
  const routines = workspace.library.routines(profile)
  const jobs = useStore(routines.state)
  const documents = useStore(shelf.documents)
  const connected = useStore(backends.connected)
  useEffect(() => {
    if (connected && routines.state.get().status !== 'loading') void routines.load(profile)
  }, [routines, profile, connected])
  const count = documents.size + (stored.value?.length ?? 0) + (jobs.value?.jobs.length ?? 0)
  return { stored, retry, routines, jobs, documents, count }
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
