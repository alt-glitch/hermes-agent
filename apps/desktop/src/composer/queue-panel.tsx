/**
 * The prompts waiting for the running turn to end, as main's composer status stack shows them
 * (`queue-panel.tsx`, `status-section.tsx`): "2 Queued", folded by default; each row its words and
 * what can be done with it. The queue is the server's (`queue.changed`); a row is taken out with
 * `turn.unqueue` first, so Edit, Steer and Delete each act at most once: a row that already
 * started (unqueue answers false) is left alone. After a person's Stop the server holds the queue:
 * the header reads "2 Queued — paused" with Resume (`turn.resume`), as main's parked queue.
 */

import type { QueuedInput } from '@hermes/wire'
import { useState } from 'react'

import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { queue as queued, queueHeld } from '../transcript/view'
import { Codicon } from '../ui/icon'
import './queue-panel.css'

const preview = (input: QueuedInput, attachmentOnly: string): string =>
  input.text.trim() || (input.attachments.length > 0 ? attachmentOnly : '')

export const QueuePanel = ({
  live,
  busy,
  onEdit,
  restored,
}: {
  readonly live: LiveSession
  readonly busy: boolean
  /** Put a row's words back in the composer (it has left the queue). */
  readonly restored?: (text: string) => void
  readonly onEdit: (text: string) => void
}) => {
  const { t } = useServices()
  const { buffer } = useChatTab()
  const entries = useStore(live.transcript, queued)
  const paused = useStore(live.transcript, queueHeld)
  const [open, setOpen] = useState(false)
  const interrupted = useStore(live.recovery)
  if (!entries.length && !interrupted.length) return null
  const take = async (input: QueuedInput, then: () => Promise<unknown> | void): Promise<void> => {
    if (await live.unqueue(input.request).catch(() => false)) await then()
  }
  return (
    <div className="composer-status" data-slot="status-section">
      {interrupted.map(({ input, attachments, refused, lost }) => (
        <div key={input.request} className="composer-queue-row" data-slot="interrupted-send">
          <Codicon name="warning" />
          <span className="composer-queue-text">
            {input.text || attachments.map(file => file.name).join(', ')}
          </span>
          {lost && (
            <span className="composer-queue-note" data-slot="queue-lost-note">
              {t.t('composer.queueLostNote')}
            </span>
          )}
          {lost ? (
            <button type="button" onClick={() => void live.sendAgain(input.request)}>
              {t.t('common.retry')}
            </button>
          ) : refused ? (
            <button
              type="button"
              onClick={() => {
                if (live.restore(input.request, buffer)) restored?.(input.text)
              }}
            >
              {t.t('zones.restore')}
            </button>
          ) : (
            <button
              type="button"
              title={t.t('promptNotices.legacySendUnconfirmed')}
              onClick={() => void live.retry(input.request)}
            >
              {t.t('common.retry')}
            </button>
          )}
          {lost ? (
            // main: Discard acknowledges the loss and lets the queued turns behind it run.
            <button
              data-slot="queue-lost-discard"
              title={t.t('composer.queueLostDiscardTip')}
              type="button"
              onClick={() => {
                live.dismiss(input.request)
                if (paused) void live.resume().catch(() => undefined)
              }}
            >
              {t.t('composer.queueLostDiscard')}
            </button>
          ) : (
            <button type="button" onClick={() => live.dismiss(input.request)}>
              {t.t('statusStack.dismiss')}
            </button>
          )}
        </div>
      ))}
      {entries.length > 0 && (
        <div className="composer-status-header">
          <button
            aria-expanded={open}
            className="composer-status-trigger"
            onClick={() => setOpen(!open)}
            type="button"
          >
            <Codicon name={open ? 'chevron-down' : 'chevron-right'} />
            <Codicon name={paused ? 'debug-pause' : 'layers'} />
            <span className="composer-status-label">
              {t.t(paused ? 'composer.queuedPaused' : 'composer.queued', { count: entries.length })}
            </span>
          </button>
          {paused && (
            <button
              className="composer-status-accessory"
              onClick={() => void live.resume().catch(() => undefined)}
              title={t.t('composer.queueResumeTip')}
              type="button"
            >
              {t.t('composer.queueResume')}
            </button>
          )}
        </div>
      )}
      {open && entries.length > 0 && (
        <div className="composer-status-body">
          {entries.map(input => (
            <div className="composer-queue-row" key={input.request}>
              <span className="composer-queue-text">{preview(input, t.t('composer.attachmentOnly'))}</span>
              {input.attachments.length > 0 && (
                <span className="composer-queue-note">
                  {t.t('composer.attachments', { count: input.attachments.length })}
                </span>
              )}
              <span className="composer-queue-actions">
                <button
                  aria-label={t.t('composer.queueEdit')}
                  className="composer-queue-action"
                  onClick={() => void take(input, () => onEdit(input.text))}
                  title={t.t('composer.queueEdit')}
                  type="button"
                >
                  <Codicon name="edit" />
                </button>
                {busy && input.mode !== 'steer' && input.attachments.length === 0 && (
                  <button
                    aria-label={t.t('composer.queueSteer')}
                    className="composer-queue-action"
                    onClick={() =>
                      void take(input, () => live.send({ text: input.text, attachments: [], mode: 'steer' }))
                    }
                    title={t.t('composer.queueSteer')}
                    type="button"
                  >
                    <Codicon name="debug-step-over" />
                  </button>
                )}
                <button
                  aria-label={t.t('composer.queueDelete')}
                  className="composer-queue-action"
                  onClick={() => void take(input, () => undefined)}
                  title={t.t('composer.queueDelete')}
                  type="button"
                >
                  <Codicon name="trash" />
                </button>
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
