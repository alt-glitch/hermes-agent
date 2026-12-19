import type { History } from '@hermes/terminal-model/history'
import { Transcript } from '@hermes/terminal-model/transcript'
import type {
  Attachment,
  Event,
  MessageId,
  NewSession,
  QueuedInput,
  Send,
  Session,
  SessionId,
  SessionInfo,
  TurnId,
  WireClient,
} from '@hermes/wire'
import { Activity } from './activity'
import { Composer } from './draft/composer'
import { problems } from './figures'
import { Questions } from './questions'
import type { Picker } from './model'
import { Reviews } from './reviews'

export class Conversation {
  readonly transcript = new Transcript()
  readonly activity = new Activity()
  picker: Picker | null = null
  info: SessionInfo | null = null
  header: Session | null = null
  older: MessageId | null = null
  unconfirmed: Send | null = null
  turn: TurnId | null = null
  phase = 'Ready'
  queue: readonly QueuedInput[] = []
  questions: Questions[] = []
  readonly reviews: Reviews
  readonly attachments: Attachment[] = []
  readonly draft: Composer
  leave: (() => void) | null = null
  constructor(
    readonly id: SessionId,
    history: History,
    public create: NewSession,
  ) {
    this.draft = new Composer(history)
    this.reviews = new Reviews(id)
  }

  get form() {
    return this.questions[0]
  }

  async withdraw(client: WireClient, input: QueuedInput, edit: boolean) {
    if (!this.queue.some(item => item.request === input.request)) return false
    const { removed } = await client.call('turn.unqueue', { session: this.id, request: input.request })
    this.queue = this.queue.filter(item => item.request !== input.request)
    if (!removed) return false
    if (edit) {
      // Keep text and files already in the editor when bringing the earlier prompt back.
      this.draft.set([input.text, this.draft.text].filter(Boolean).join('\n'), { pasted: this.draft.pasted })
      this.attachments.unshift(...input.attachments)
    }
    return true
  }

  apply(event: Event) {
    this.transcript.apply(event)
    switch (event.kind) {
      case 'reset': {
        const state = event.state
        this.turn = state?.turn?.id ?? null
        this.phase = state?.turn?.phase ?? 'Ready'
        this.queue = state?.queue ?? []
        this.questions =
          state?.prompts.map(p => this.questions.find(q => q.prompt.id === p.id) ?? new Questions(p)) ?? []
        break
      }
      case 'prompt.opened':
        this.questions.push(new Questions(event.prompt))
        break
      case 'prompt.closed':
        this.questions = this.questions.filter(q => q.prompt.id !== event.prompt)
        if (event.outcome === 'expired') this.transcript.note('warn', 'The question expired.')
        break
      case 'queue.changed':
        this.queue = event.queue
        break
      case 'turn.started':
        this.turn = event.turn
        this.phase = 'requesting'
        break
      case 'turn.phase':
        this.phase = event.phase
        break
      case 'turn.stopping':
        this.phase = 'Stopping'
        break
      case 'turn.finished':
        this.turn = null
        this.phase = 'Ready'
        if (event.error) this.transcript.note('error', event.error)
        break
      case 'notice':
        this.transcript.note(
          event.level === 'error' ? 'error' : event.level === 'warning' ? 'warn' : 'system',
          event.text,
        )
        break
      case 'session.updated':
        this.header = event.session
        break
      case 'plugin.event':
        if (event.plugin !== 'hermes-tern') break
        if (event.event === 'charts.authored') this.activity.charts.receive(event.payload)
        if (event.event === 'figures.checked') {
          for (const issue of problems(event.payload)) this.transcript.note('warn', issue)
        }
        break
      case 'delegation.changed':
        this.activity.delegations.set(event.delegation.id, event.delegation)
        break
      case 'program.changed':
        break
      case 'process.changed':
        this.activity.processes.set(event.process.id, event.process)
        break
      case 'config.changed':
      case 'bot_relay.outbox.pending':
      case 'history.rewound':
      case 'prompt.progress': // tern answers a clarify whole; a lock another client made closes it the same way
      case 'process.output':
      case 'message.committed':
      case 'message.started':
      case 'reasoning.delta':
      case 'sessions.changed':
      case 'text.delta':
      case 'tool.finished':
      case 'tool.progress':
      case 'tool.started':
        break
    }
  }
}
