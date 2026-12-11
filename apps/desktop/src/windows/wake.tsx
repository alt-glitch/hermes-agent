/**
 * The wake-word cue: a light at the top of the screen while Hermes listens. Main opens this
 * window only while the cue shows, so it starts capturing and follows main's `wake.state`.
 */

import type { WakeState } from '@hermes/desktop-ipc'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import './wake.css'

export const WakeCue = () => {
  const { bridge } = useServices()
  const [state, setState] = useState<WakeState>('capturing')
  useEffect(() => bridge.on('wake.state', setState), [bridge])
  return (
    <main aria-hidden className="wake-cue" data-state={state}>
      <div className="wake-cue-light" />
    </main>
  )
}
