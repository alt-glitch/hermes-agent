/**
 * Quick Entry: the small window the global chord summons. One line to type into and a choice of
 * where it goes (the current chat, a new one, or a recent chat); Enter hands it to the main window
 * through main, Escape or leaving dismisses. Recent chats come from this window's own backend
 * connection.
 */

import { useEffect, useReducer, useRef } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { canSubmit, initialDraft, quickDraft } from './quick-draft'
import './quick-entry.css'

const CURRENT = 'current'
const NEW = 'new'
const RECENT_LIMIT = 8

export const QuickEntry = () => {
  const { bridge, sessions, backends } = useServices()
  const list = sessions(backends.home())
  const recent = useStore(list.state, state => state.value?.sessions ?? NONE)
  const connected = useStore(list.state, state => state.status !== 'failed' && state.value !== null)
  const [draft, dispatch] = useReducer(quickDraft, initialDraft)
  const input = useRef<HTMLInputElement>(null)
  const waiting = useRef(false)
  useEffect(() => {
    if (connected) input.current?.focus()
  }, [connected])
  useEffect(() => {
    const focus = () => {
      input.current?.focus()
      void list.load(backends.home())
    }
    window.addEventListener('focus', focus)
    return () => window.removeEventListener('focus', focus)
  }, [list, backends])
  useEffect(() => bridge.on('quickEntry.lateResult', event => dispatch({ type: 'late', ...event })), [bridge])
  useEffect(
    () =>
      bridge.on('quickEntry.shown', () => {
        dispatch({ type: 'shown' })
        input.current?.focus()
      }),
    [bridge],
  )
  useEffect(
    () =>
      bridge.on('app.command', command => {
        if (command === 'close-tab') bridge.send('quickEntry.dismiss')
      }),
    [bridge],
  )
  const listed = recent
    .filter(session => !session.archived)
    .toSorted((a, b) => b.last_active_at - a.last_active_at)
    .slice(0, RECENT_LIMIT)

  const missing =
    draft.target !== CURRENT && draft.target !== NEW && !listed.some(item => item.id === draft.target)
  const submit = async () => {
    if (!connected || waiting.current || !canSubmit(draft) || missing) return
    waiting.current = true
    dispatch({ type: 'send' })
    try {
      const result = await bridge.invoke('quickEntry.submit', {
        text: draft.text.trim(),
        target: draft.target,
        connection: backends.connection,
      })
      dispatch({ type: 'ack', result })
    } catch {
      dispatch({
        type: 'ack',
        result: {
          ok: false,
          code: 'unconfirmed',
          retryable: false,
          message: 'Delivery is unconfirmed. Check the chat before trying again.',
        },
      })
    } finally {
      waiting.current = false
    }
  }

  return (
    <div className="quick-entry">
      <div className="quick-entry-card">
        <div className="quick-entry-line">
          <span aria-hidden className="quick-entry-prompt">
            ›
          </span>
          <input
            aria-label="Quick Entry"
            autoCapitalize="off"
            autoComplete="off"
            autoCorrect="off"
            className="quick-entry-input"
            data-connected={connected}
            disabled={!connected}
            onChange={event => dispatch({ type: 'edit', text: event.currentTarget.value })}
            onKeyDown={event => {
              if (event.nativeEvent.isComposing || event.keyCode === 229) return
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                void submit()
              } else if (event.key === 'Escape') {
                event.preventDefault()
                bridge.send('quickEntry.dismiss')
              }
            }}
            placeholder={connected ? 'Ask Hermes…' : 'Not connected — open Hermes to reconnect'}
            maxLength={100000}
            readOnly={draft.sending}
            ref={input}
            spellCheck={false}
            value={draft.text}
          />
        </div>
        <div className="quick-entry-line quick-entry-target-line">
          <label className="quick-entry-label" htmlFor="quick-entry-target">
            Send to
          </label>
          <select
            aria-label="Target session"
            className="quick-entry-target"
            disabled={!connected || draft.sending}
            id="quick-entry-target"
            onChange={event => dispatch({ type: 'target', target: event.currentTarget.value })}
            value={draft.target}
          >
            <option value={CURRENT}>Current chat</option>
            <option value={NEW}>New session</option>
            {missing && (
              <option value={draft.target} disabled>
                Choose another chat
              </option>
            )}
            {listed.map(session => (
              <option key={session.id} value={session.id}>
                {session.title?.trim() || session.id}
              </option>
            ))}
          </select>
          {draft.sending && <span role="status">Sending…</span>}
          {!connected && (
            <button type="button" onClick={() => void list.retry()}>
              Reconnect
            </button>
          )}
        </div>
        {draft.problem && (
          <div role="alert" className="quick-entry-problem">
            {draft.problem.message}
          </div>
        )}
      </div>
    </div>
  )
}
