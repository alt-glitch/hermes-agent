/**
 * The question a slash command typed in this chat asks before it runs: main's confirm before a
 * destructive command (`/undo`: once, always, cancel) and a plugin command's picker (`/delegation`),
 * drawn like the approval card. A choice runs the same line again with the answer
 * (`commands.run` `answer` / `picked`); the next answer may be another question.
 */

import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { useCommandOutcome } from './command-outcome'

export const CommandQuestionCard = ({ live }: { readonly live: LiveSession }) => {
  const { t } = useServices()
  const question = useStore(live.question)
  const apply = useCommandOutcome(live)
  const [busy, setBusy] = useState(false)
  if (question === null) return null
  const { ask, command } = question
  const choose = (key: string | null) => () => {
    setBusy(true)
    void live
      .answer(key)
      .then(apply)
      .finally(() => setBusy(false))
  }
  return (
    <div className="card-wrap" data-slot="command-question">
      <div className="card-surface">
        <article aria-label={command} className="approval-card">
          <div className="approval-head">
            <span>{ask.title}</span>
          </div>
          {ask.kind === 'confirm' && ask.detail !== '' && <pre className="approval-detail">{ask.detail}</pre>}
          <div className="approval-actions" data-kind={ask.kind}>
            {ask.choices.map(choice => (
              <button
                className={choice.key === 'cancel' ? 'approval-button' : 'approval-button approval-run'}
                disabled={busy}
                key={choice.key}
                onClick={choose(choice.key)}
                title={choice.detail || undefined}
                type="button"
              >
                {choice.label}
              </button>
            ))}
            {ask.kind === 'pick' && (
              <button className="approval-button" disabled={busy} onClick={choose(null)} type="button">
                {t.t('common.cancel')}
              </button>
            )}
          </div>
        </article>
      </div>
    </div>
  )
}
