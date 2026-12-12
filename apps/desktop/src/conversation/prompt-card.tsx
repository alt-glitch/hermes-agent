/**
 * A question the agent is waiting on, answered here: an approval (Run, Reject, Always allow…),
 * a clarify set (choices or a typed answer per question, Skip, Confirm and continue), or a
 * secret. Each answer goes once per prompt id (`turn.respond`); the card leaves when the server
 * closes the prompt, never before (T12).
 */

import type { ApprovalPrompt, ClarifyPrompt, Prompt, SecretPrompt } from '@hermes/wire'
import { DropdownMenu } from 'radix-ui'
import { useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { composing } from '../core/ime'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { Codicon } from '../ui/icon'
import { toolTitle } from './tool-title'
import './prompt-card.css'

const useAnswer = (live: LiveSession, id: Prompt['id']) => {
  const [busy, setBusy] = useState(false)
  return {
    busy,
    answer: (answer: Parameters<LiveSession['respond']>[1]): void => {
      if (busy) return
      setBusy(true)
      // The answer goes; the composer takes the keyboard back, as in main.
      document.querySelector<HTMLElement>('[data-composer-input]')?.focus()
      void live.respond(id, answer).catch(() => setBusy(false))
    },
  }
}

/** The tool call the question is about, as its row reads while it waits. */
const CallLine = ({ live, prompt }: { readonly live: LiveSession; readonly prompt: Prompt }) => {
  const { t } = useServices()
  const tool = useStore(live.transcript, s => s.turn?.tools.find(x => x.call === prompt.call) ?? null)
  if (tool === null) return null
  const title = toolTitle(t, tool.name, tool.arguments, false)
  return (
    <div className="card-call">
      <div className="scaffold-row">
        <button className="scaffold-button" type="button">
          <span className="scaffold-label-group">
            <span className="scaffold-label">{title}</span>
          </span>
          <span aria-hidden className="scaffold-chevron">
            <Codicon name="chevron-right" />
          </span>
        </button>
      </div>
    </div>
  )
}

const Approval = ({ live, prompt }: { readonly live: LiveSession; readonly prompt: ApprovalPrompt }) => {
  const { t } = useServices()
  const { busy, answer } = useAnswer(live, prompt.id)
  const offered = (decision: ApprovalPrompt['choices'][number]) => prompt.choices.includes(decision)
  const decide = (decision: ApprovalPrompt['choices'][number]) => () => {
    if (offered(decision)) answer({ kind: 'approval', decision })
  }
  return (
    <div className="card-wrap">
      <div className="card-surface">
        <article
          className="approval-card"
          onKeyDownCapture={event => {
            // Each button (including Reject) and menu item owns its activation.
            // A held key or an IME confirmation must never authorize a command.
            if (
              (event.key === 'Enter' || event.key === ' ') &&
              (event.repeat || composing(event.nativeEvent))
            ) {
              event.preventDefault()
              event.stopPropagation()
            }
          }}
        >
          <div className="approval-head">
            <Codicon name="terminal" />
            <span>{t.t('assistant.approval.command')}</span>
          </div>
          <pre className="approval-detail">{prompt.detail}</pre>
          <div className="approval-actions">
            {offered('deny') && (
              <button className="approval-button" disabled={busy} onClick={decide('deny')} type="button">
                {t.t('assistant.approval.reject')}
              </button>
            )}
            {(offered('session') || offered('always')) && (
              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild disabled={busy}>
                  <button
                    aria-label={t.t('assistant.approval.moreOptions')}
                    className="approval-button approval-more"
                    type="button"
                  >
                    {t.t('assistant.approval.alwaysAllowMenu')}
                    <Codicon name="chevron-down" />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content align="end" className="approval-menu" sideOffset={4}>
                    {offered('session') && (
                      <DropdownMenu.Item className="approval-menu-item" onSelect={decide('session')}>
                        {t.t('assistant.approval.allowSession')}
                      </DropdownMenu.Item>
                    )}
                    {offered('always') && (
                      <DropdownMenu.Item className="approval-menu-item" onSelect={decide('always')}>
                        {t.t('assistant.approval.alwaysAllow')}
                      </DropdownMenu.Item>
                    )}
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            )}
            {offered('once') && (
              <button
                className="approval-button approval-run"
                disabled={busy}
                onClick={decide('once')}
                type="button"
              >
                {t.t('assistant.approval.run')} <span className="approval-enter">↵</span>
              </button>
            )}
          </div>
        </article>
      </div>
    </div>
  )
}

type Draft = Readonly<Record<string, readonly string[]>>

const Clarify = ({ live, prompt }: { readonly live: LiveSession; readonly prompt: ClarifyPrompt }) => {
  const { t } = useServices()
  const { busy, answer } = useAnswer(live, prompt.id)
  const [picked, setPicked] = useState<Draft>({})
  const [typed, setTyped] = useState<Readonly<Record<string, string>>>({})
  const answered = prompt.questions.filter(
    q => (picked[q.id]?.length ?? 0) > 0 || (typed[q.id] ?? '').trim() !== '',
  ).length
  const submit = (event?: FormEvent): void => {
    event?.preventDefault()
    const answers: Record<string, string | readonly string[] | null> = {}
    for (const q of prompt.questions) {
      const free = (typed[q.id] ?? '').trim()
      const chosen = picked[q.id] ?? []
      const all = free === '' ? chosen : [...chosen, free]
      answers[q.id] = all.length === 0 ? null : q.multi_select ? all : (all[0] ?? null)
    }
    answer({ kind: 'clarify', answers })
  }
  const skip = (): void =>
    answer({ kind: 'clarify', answers: Object.fromEntries(prompt.questions.map(q => [q.id, null])) })
  return (
    <form className="clarify-card" onSubmit={submit}>
      <div className="card-surface clarify-shell">
        <div className="clarify-head">
          <span className="clarify-progress">
            {prompt.questions.length === 1
              ? t.t('assistant.clarify.oneQuestion')
              : t.t('assistant.clarify.questionProgress', { answered, total: prompt.questions.length })}
          </span>
          <Codicon name="comment-discussion" />
        </div>
        {prompt.questions.map(q => (
          <fieldset className="clarify-question" key={q.id}>
            <legend className="clarify-text">{q.question}</legend>
            <span className="clarify-hint">
              {q.multi_select
                ? t.t('assistant.clarify.multiSelectHint')
                : t.t('assistant.clarify.singleSelectHint')}
            </span>
            {q.choices.map(choice => {
              const on = picked[q.id]?.includes(choice) ?? false
              return (
                <label className="clarify-choice" data-on={on} key={choice}>
                  <input
                    checked={on}
                    disabled={busy}
                    name={q.id}
                    onChange={() =>
                      setPicked(current => {
                        const list = current[q.id] ?? []
                        const next = q.multi_select
                          ? on
                            ? list.filter(c => c !== choice)
                            : [...list, choice]
                          : [choice]
                        return { ...current, [q.id]: next }
                      })
                    }
                    type={q.multi_select ? 'checkbox' : 'radio'}
                  />
                  <span>{choice}</span>
                </label>
              )
            })}
            <input
              aria-label={q.choices.length === 0 ? q.question : t.t('assistant.clarify.other')}
              className="clarify-other"
              disabled={busy}
              onChange={event => {
                const value = event.currentTarget.value
                setTyped(current => ({ ...current, [q.id]: value }))
                if (!q.multi_select && value !== '') setPicked(current => ({ ...current, [q.id]: [] }))
              }}
              placeholder={
                q.choices.length === 0 ? t.t('assistant.clarify.placeholder') : t.t('assistant.clarify.other')
              }
              value={typed[q.id] ?? ''}
            />
          </fieldset>
        ))}
      </div>
      <div className="clarify-confirm">
        <button className="approval-button" disabled={busy} onClick={skip} type="button">
          {t.t('assistant.clarify.skip')}
        </button>
        <button className="approval-button approval-run" disabled={busy || answered === 0} type="submit">
          {t.t('assistant.clarify.confirmAndContinueLabel')}
        </button>
      </div>
    </form>
  )
}

const Secret = ({ live, prompt }: { readonly live: LiveSession; readonly prompt: SecretPrompt }) => {
  const { t } = useServices()
  const { busy, answer } = useAnswer(live, prompt.id)
  const [value, setValue] = useState('')
  return (
    <form
      className="card-surface secret-card"
      onSubmit={event => {
        event.preventDefault()
        answer({ kind: 'secret', value })
      }}
    >
      <div className="clarify-text">{prompt.description || prompt.name}</div>
      <input
        aria-label={prompt.name}
        autoComplete="off"
        className="clarify-other"
        disabled={busy}
        onChange={event => setValue(event.currentTarget.value)}
        type="password"
        value={value}
      />
      <div className="clarify-confirm">
        <button
          className="approval-button"
          disabled={busy}
          onClick={() => answer({ kind: 'secret', value: null })}
          type="button"
        >
          {t.t('assistant.clarify.skip')}
        </button>
        <button className="approval-button approval-run" disabled={busy || value === ''} type="submit">
          {t.t('assistant.clarify.confirmAndContinueLabel')}
        </button>
      </div>
    </form>
  )
}

export const PromptCard = ({ live, prompt }: { readonly live: LiveSession; readonly prompt: Prompt }) => (
  <>
    <CallLine live={live} prompt={prompt} />
    <div className="card-slot">
      {prompt.kind === 'approval' ? (
        <Approval live={live} prompt={prompt} />
      ) : prompt.kind === 'clarify' ? (
        <Clarify live={live} prompt={prompt} />
      ) : (
        <Secret live={live} prompt={prompt} />
      )}
    </div>
  </>
)
