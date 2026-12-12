/** The composer's busy routing for the words and files it holds now (see `busy.ts`). */

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { busyAction, busyInputMode, canSteer, hasPayload, type BusyAction } from './busy'

export interface SendRoute {
  /** What Enter does now. Null sends normally if there is content, otherwise does nothing. */
  readonly enter: BusyAction | null
  /** A completed transcript may change the draft before React renders again. */
  forDraft(text: string, files: number): BusyAction | null
  /** Something to send: words or files. */
  readonly payload: boolean
  /** Mid-turn words that can steer (main draws its Steer button on this). */
  readonly steer: boolean
  /** Mid-turn, something to send, no card waiting (main's portal draws Queue on this). */
  readonly queue: boolean
}

export const useSendRoute = (input: {
  readonly busy: boolean
  readonly card: boolean
  readonly text: string
  readonly files: number
}): SendRoute => {
  const { config } = useServices()
  const mode = useStore(config.state, held => busyInputMode(held.value ?? null))
  const state = { ...input, mode }
  const payload = hasPayload(state)
  return {
    enter: busyAction(state),
    forDraft: (text, files) => busyAction({ ...state, text, files }),
    payload,
    steer: canSteer(state),
    queue: input.busy && payload && !input.card,
  }
}
