/**
 * Quick Entry: the small window the global chord summons. One line to type into and a choice of
 * where it goes (the current chat, a new one, or a recent chat); Enter hands it to the main window
 * through main, Escape or leaving dismisses. Recent chats come from this window's own backend
 * connection.
 */

import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import './quick-entry.css'

const CURRENT = 'current'
const NEW = 'new'
const RECENT_LIMIT = 8

export const QuickEntry = () => {
  const { bridge, sessions, backends } = useServices()
  const recent = useStore(sessions(backends.home()).state, state => state.value?.sessions ?? NONE)
  const connected = useStore(sessions(backends.home()).state, state => state.status === 'ready')
  const [draft, setDraft] = useState('')
  const [target, setTarget] = useState(CURRENT)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => input.current?.focus(), [])
  const listed = recent
    .filter(session => !session.archived)
    .toSorted((a, b) => b.last_active_at - a.last_active_at)
    .slice(0, RECENT_LIMIT)

  const submit = () => {
    const text = draft.trim()
    if (text === '' || !connected) return
    // The current chat is main's default target; anything else names it.
    void bridge.invoke('quickEntry.submit', target === CURRENT ? { text } : { text, target })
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
            onChange={event => setDraft(event.currentTarget.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                submit()
              } else if (event.key === 'Escape') {
                event.preventDefault()
                bridge.send('quickEntry.dismiss')
              }
            }}
            placeholder={connected ? 'Ask Hermes…' : 'Not connected — open Hermes to reconnect'}
            ref={input}
            spellCheck={false}
            value={draft}
          />
        </div>
        <div className="quick-entry-line quick-entry-target-line">
          <label className="quick-entry-label" htmlFor="quick-entry-target">
            Send to
          </label>
          <select
            aria-label="Target session"
            className="quick-entry-target"
            disabled={!connected}
            id="quick-entry-target"
            onChange={event => setTarget(event.currentTarget.value)}
            value={target}
          >
            <option value={CURRENT}>Current chat</option>
            <option value={NEW}>New session</option>
            {listed.map(session => (
              <option key={session.id} value={session.id}>
                {session.title ?? ''}
              </option>
            ))}
          </select>
        </div>
      </div>
    </div>
  )
}
