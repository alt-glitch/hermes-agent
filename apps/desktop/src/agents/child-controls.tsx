import type { Child, ChildAction } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import type { LiveSession } from '../session/live'

interface Props {
  readonly parent: LiveSession
  readonly tree: string
  readonly child: Child
}

type Receipt = 'idle' | 'sending' | 'stopping' | 'steerQueued' | 'stopRequested' | 'requestRejected'

export const ChildControls = ({ parent, tree, child }: Props) => {
  const { t } = useServices()
  const [message, setMessage] = useState('')
  const [state, setState] = useState<Receipt>('idle')
  const pending = state === 'sending' || state === 'stopping' || state === 'stopRequested'
  const send = async (action: ChildAction) => {
    if (pending) return
    setState(action.kind === 'stop' ? 'stopping' : 'sending')
    try {
      const accepted = await parent.controlChild(tree, child.subagent, action)
      if (!accepted) setState('requestRejected')
      else if (action.kind === 'stop') setState('stopRequested')
      else {
        setState('steerQueued')
        setMessage('')
      }
    } catch {
      setState('requestRejected')
    }
  }
  return (
    <form
      className="agent-controls"
      onSubmit={event => {
        event.preventDefault()
        if (message.trim()) void send({ kind: 'steer', message: message.trim() })
      }}
    >
      {child.state.kind === 'running' && (
        <>
          <input
            aria-label={t.t('agents.steerPlaceholder')}
            disabled={pending}
            placeholder={t.t('agents.steerPlaceholder')}
            value={message}
            onChange={event => {
              setState('idle')
              setMessage(event.target.value)
            }}
          />
          <button type="submit" disabled={pending || !message.trim()}>
            {t.t('agents.steer')}
          </button>
        </>
      )}
      <button type="button" disabled={pending} onClick={() => void send({ kind: 'stop' })}>
        {t.t('statusStack.stop')}
      </button>
      {(state === 'steerQueued' || state === 'stopRequested' || state === 'requestRejected') && (
        <span role="status">{t.t(`agents.${state}`)}</span>
      )}
    </form>
  )
}
