import { useEffect } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { shownStatus } from '../transcript/view'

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
