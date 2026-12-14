/**
 * Questions the agent is waiting on (approval, clarify, secret), as cards. The open set is the
 * prompts opened minus the prompts closed; a closed id is remembered so a replayed `prompt.opened`
 * never brings its card back, and a `reset` replaces the open set with the server's (bug class T12).
 */

import type { Event, Prompt, PromptId } from '@hermes/wire'

export class Prompts {
  private readonly open = new Map<PromptId, Prompt>()
  private readonly closed = new Set<PromptId>()

  apply(event: Event): boolean {
    switch (event.kind) {
      case 'prompt.opened':
        if (this.closed.has(event.prompt.id) || this.open.has(event.prompt.id)) return false
        this.open.set(event.prompt.id, event.prompt)
        return true
      case 'prompt.closed':
        this.closed.add(event.prompt)
        return this.open.delete(event.prompt)
      case 'reset': {
        const live = event.state?.prompts ?? []
        const ids = new Set(live.map(p => p.id))
        for (const id of this.open.keys()) {
          if (!ids.has(id)) {
            this.open.delete(id)
            this.closed.add(id)
          }
        }
        for (const prompt of live) if (!this.closed.has(prompt.id)) this.open.set(prompt.id, prompt)
        return true
      }
      case 'config.changed':
      case 'bot_relay.outbox.pending':
      case 'history.rewound':
      case 'message.committed':
      case 'message.started':
      case 'notice':
      case 'plugin.event':
      case 'queue.changed':
      case 'reasoning.delta':
      case 'session.updated':
      case 'sessions.changed':
      case 'delegation.changed':
      case 'process.changed':
      case 'process.output':
      case 'program.changed':
      case 'text.delta':
      case 'tool.finished':
      case 'tool.progress':
      case 'tool.started':
      case 'turn.finished':
      case 'turn.phase':
      case 'turn.started':
      case 'turn.stopping':
        return false
      default: {
        const _exhaustive: never = event
        return _exhaustive
      }
    }
  }

  /** Answered here: the card goes at once; the server's `prompt.closed` confirms it later. */
  answered(id: PromptId): void {
    this.closed.add(id)
    this.open.delete(id)
  }

  /** The card on screen: the oldest open prompt. */
  current(): Prompt | null {
    for (const prompt of this.open.values()) return prompt
    return null
  }

  all(): Prompt[] {
    return [...this.open.values()]
  }

  clear(): void {
    this.open.clear()
    this.closed.clear()
  }
}
