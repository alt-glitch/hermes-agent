import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { agentName } from './label'

/** Read only this window's inventory. Opening a conversation must not wake another profile. */
export const useAgentName = (profile: string) =>
  useStore(useServices().profiles.state, state =>
    agentName(profile, state.value?.profiles.find(item => item.name === profile)?.display_name),
  )
