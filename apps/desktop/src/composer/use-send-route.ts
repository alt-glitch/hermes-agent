/** The composer's busy routing for the words and files it holds now (see `busy.ts`). */

import type { BusyMode } from '@hermes/wire'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { busyInputMode, canQueue, canSteer, enterMode, type BusyState } from './busy'

export interface SendRoute {
  /** How Enter sends now; null while the agent is idle. */
  readonly enter: BusyMode | null
  /** The Steer button (main: mid-turn, words alone, no card, Enter not already steering). */
  readonly steer: boolean
  /** The Queue button (main: mid-turn, something to send, no card, Enter not already queueing). */
  readonly queue: boolean
  readonly state: BusyState
}

export const useSendRoute = (input: {
  readonly busy: boolean
  readonly card: boolean
  readonly text: string
  readonly files: number
}): SendRoute => {
  const { config } = useServices()
  const mode = useStore(config.state, held => busyInputMode(held.value ?? null))
  const state: BusyState = { ...input, mode }
  return { enter: enterMode(state), steer: canSteer(state), queue: canQueue(state), state }
}
