import { PruneReminder } from '@hermes/terminal-model/prune-reminder'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { offered, paletteItems, type Item } from '@hermes/terminal-model/palette'
import { Conversation } from './conversation'
import { checkFigures } from './figures'
import { History } from '@hermes/terminal-model/history'
import {
  field,
  newRequestId,
  newSessionId,
  parseId,
  RpcError,
  type Answer,
  type Attachment,
  type BusyMode,
  type Command,
  type ConversationPage,
  type Cursor,
  type QueuedInput,
  type Send,
  type SessionId,
  type WireClient,
} from '@hermes/wire'
import type { Key } from '@stencil-hq/tern'
import { forget, remember, type Launch } from './launch'
import { currentEffort, effortCommand, modelCommand } from './model'
import { preferences, savePreference } from './preferences'
import { Colors, THEMES } from './theme'
import type { Questions } from './questions'

const PLUGIN = 'hermes-tern'

interface Results {
  query: string
  page: ConversationPage
}

export class Pane {
  readonly reminder = new PruneReminder()
  private checkDisk(): void {
    void this.reminder.refresh(this.client, detail => {
      if (this.closed) return
      if (detail) this.chat.transcript.note('warn', detail)
      this.draw()
    })
  }

  private readonly history: History
  private items: Item[] = []
  private readonly drafts = new Map<SessionId, { text: string; attachments: Attachment[] }>()
  private leaveServer?: () => void
  private hiddenPalette = ''
  private selectedIndex = 0
  private previousQuery = ''
  progress: string
  readonly colors: Colors
  showReasoning = true
  reasoningFull = false
  chat: Conversation
  results: Results | null = null
  mode: BusyMode = 'queue'
  online = false
  working = false
  error = ''
  closed = false

  constructor(
    readonly client: WireClient,
    readonly spec: Launch,
    readonly draw: () => void,
    readonly quit: () => void,
    stylesheet: (css: string | null) => void,
  ) {
    this.colors = new Colors(client, spec.home, stylesheet)
    this.progress = spec.toolProgress
    this.history = new History(join(spec.home, '.hermes_history'))
    this.chat = new Conversation(newSessionId(), this.history, spec.create)
  }

  report(error: unknown) {
    this.error = error instanceof Error ? error.message : String(error)
    this.draw()
  }

  get suggestions() {
    const { form, draft } = this.chat
    if (form || !/^\/[^\s]*$/.test(draft.text) || this.hiddenPalette === draft.text) return []
    return offered(this.items, draft.text).slice(0, 6)
  }

  get selected() {
    return this.chat.draft.text === this.previousQuery ? this.selectedIndex : 0
  }

  complete(name: string) {
    this.chat.draft.set(name + ' ')
    this.hiddenPalette = ''
    this.draw()
  }

  private async commands() {
    const chat = this.chat
    const { commands } = await this.client.call('commands.list', {
      session: chat.id,
      cwd: chat.info?.cwd ?? this.spec.paneCwd,
    })
    if (chat !== this.chat) return
    const local: Command[] = [
      ['attach', 'Include a local file'],
      ['model', 'Choose a model for this conversation'],
      ['effort', 'Choose a reasoning effort for this conversation'],
      ['theme', 'Preview Tern, Nous or Hermes skin colors'],
      ['skin', 'Choose a Hermes skin for this profile'],
      ['older', 'Read earlier messages'],
      ['sessions', 'Switch conversations'],
      ['agents', 'Show delegated work'],
      ['ps', 'Show background processes'],
      ['prs', 'Open linked pull requests in Tern'],
      ['chart', 'Chart redacted process output with the chart model'],
      ['steer', 'Send further prompts at the next tool boundary'],
      ['queue', 'Wait for this turn to finish before sending further prompts'],
      ['interrupt', 'Stop the active turn when sending further prompts'],
    ].flatMap(([name, description]) =>
      name && description && !commands.some(item => item.name === name && item.category !== 'Skills')
        ? [{ name, description, runs: 'client', shared: false, aliases: [], args: '', category: 'Tern' }]
        : [],
    )
    this.items = paletteItems([...commands, ...local], [], command => command.shared)
    this.draw()
  }

  async start() {
    let resume = this.spec.resume
    if (resume && this.spec.restored) {
      const { result } = await this.client.call('plugin.call', {
        plugin: PLUGIN,
        method: 'viewer.shown',
        params: { ids: [resume] },
      })
      if (field(result, 'shown') === true) resume = ''
    }
    const id = resume ? parseId('SessionId', resume) : null
    if (resume && !id) throw new Error('Session not found: ' + resume)
    if (id && this.spec.worktree && this.spec.create.cwd) {
      await this.client.call('sessions.update', { session: id, cwd: this.spec.create.cwd })
    }
    // Config edits are sent on the profile stream, separate from chat events.
    this.leaveServer = await this.client.follow(null, event => {
      if (event.kind !== 'config.changed' || !this.online) return
      this.checkDisk()
      void this.commands().catch((error: unknown) => this.report(error))
      if (this.colors.mode === 'skin' || this.colors.preview === 'skin')
        void this.colors.skinCommand('').catch((error: unknown) => this.report(error))
    })
    await this.open(id)
    this.online = true
    this.checkDisk()
    if (resume && this.spec.restored)
      this.chat.transcript.note('system', 'Restored this pane’s conversation.')
    this.chat.draft.set(this.spec.query)
    this.draw()
    if (this.spec.image || this.spec.query)
      await this.run(async () => {
        if (this.spec.image) await this.attachPath(this.spec.image)
        if (this.spec.query) await this.submit()
      })
  }

  private viewer(chat: Conversation, show: boolean) {
    return this.client.call('plugin.call', {
      plugin: PLUGIN,
      method: show ? 'viewer.set' : 'viewer.clear',
      session: chat.id,
      params: { pid: process.pid, ...(show ? { tern: this.spec.tern } : {}) },
    })
  }

  private async refresh(chat: Conversation) {
    const session = chat.id
    const page = await this.client.call('sessions.messages', { session, limit: 100 })
    chat.transcript.history(page.messages)
    chat.older = page.more ? (page.messages[0]?.id ?? null) : null
  }

  private async linked(chat: Conversation) {
    await chat.reviews.refresh(this.client)
    if (this.chat !== chat || this.closed) return
    chat.reviews.publish(this.spec, chat.info?.cwd ?? this.spec.paneCwd)
    this.draw()
  }

  async reconnected() {
    const chat = this.chat
    await this.viewer(chat, true)
    this.error = ''
    if (chat.unconfirmed) {
      try {
        await this.deliver(chat, chat.unconfirmed)
      } catch (error) {
        if (chat.unconfirmed) throw error
        this.report(error)
      }
    }
    // A first turn may have completed while offline, before any header reached this pane.
    if (!chat.header) {
      try {
        chat.header = await this.client.call('sessions.get', { session: chat.id })
      } catch (error) {
        if (!(error instanceof RpcError && error.kind === 'not_found')) throw error
      }
    }
    if (chat.header) await Promise.all([this.refresh(chat), chat.activity.load(this.client, chat.id)])
    await Promise.all([this.linked(chat), this.commands()])
    if (this.colors.mode === 'skin' || this.colors.preview === 'skin')
      await this.colors.skinCommand('').catch((error: unknown) => this.report(error))
    this.online = true
    this.checkDisk()
    this.draw()
  }

  async open(id: SessionId | null) {
    if (id === this.chat.id && this.chat.leave) {
      this.results = null
      return
    }
    const chat = new Conversation(id ?? newSessionId(), this.history, this.spec.create)
    const session = chat.id
    if (id) chat.header = await this.client.call('sessions.get', { session })
    await this.viewer(chat, true)
    try {
      // Follow first so messages committed during the history read are deduplicated by id.
      chat.leave = await this.client.follow(session, event => {
        chat.apply(event)
        if (
          event.kind === 'plugin.event' &&
          event.plugin === PLUGIN &&
          event.event === 'pull_requests.changed'
        ) {
          // The event only invalidates the list. A delegated agent can change it, too.
          void this.linked(chat).catch((error: unknown) => this.report(error))
        }
        if (event.kind === 'message.committed' && event.message.role === 'assistant') {
          const text = event.message.parts.map(p => (p.kind === 'text' ? p.text : '')).join('')
          void checkFigures(this.client, session, text)?.catch((error: unknown) => this.report(error))
        }
        if (event.kind === 'history.rewound') {
          chat.transcript.clear()
          void this.refresh(chat)
            .then(this.draw)
            .catch((error: unknown) => this.report(error))
        }
        if (chat === this.chat) this.draw()
      })
      if (id) await Promise.all([this.refresh(chat), chat.activity.load(this.client, session)])
      try {
        chat.info = await this.client.call('session.info', { session, create: id ? null : chat.create })
      } catch (error) {
        // Configuration can be fixed from the command line in this pane.
        chat.transcript.note('warn', error instanceof Error ? error.message : 'Session settings unavailable')
      }
      remember(this.spec, session)
    } catch (error) {
      chat.leave?.()
      await this.viewer(chat, false).catch(() => undefined)
      throw error
    }
    const old = this.chat
    if (old.header && (old.draft.text || old.attachments.length)) {
      this.drafts.set(old.id, { text: old.draft.text, attachments: [...old.attachments] })
    }
    const saved = this.drafts.get(session)
    if (saved) {
      chat.draft.set(saved.text)
      chat.attachments.push(...saved.attachments)
      this.drafts.delete(session)
    }
    this.chat = chat
    const settings = preferences(this.spec.home)
    this.showReasoning = settings.thoughts
    this.reasoningFull = settings.full
    await this.colors.load(settings.theme).catch((error: unknown) => this.report(error))
    this.results = null
    if (old.leave) {
      old.leave()
      await this.viewer(old, false)
    }
    if (id) await this.linked(chat)
    else chat.reviews.publish(this.spec, chat.info?.cwd ?? this.spec.paneCwd)
    this.items = []
    await this.commands().catch((error: unknown) => this.report(error))
    this.draw()
  }

  async close() {
    if (this.closed) return
    this.closed = true
    forget(this.spec)
    this.chat.leave?.()
    this.leaveServer?.()
    try {
      if (this.online) await this.viewer(this.chat, false)
    } finally {
      this.quit()
    }
  }

  async older() {
    const chat = this.chat
    if (!chat.older) return
    const page = await this.client.call('sessions.messages', {
      session: chat.id,
      before: chat.older,
      limit: 100,
    })
    chat.transcript.history(page.messages)
    chat.older = page.more ? (page.messages[0]?.id ?? null) : null
  }

  async search(query: string, after: Cursor | null = null) {
    this.chat.picker = null
    this.results = { query, page: await this.client.call('sessions.query', { text: query, after, limit: 8 }) }
  }

  async attachPath(path: string) {
    const chat = this.chat
    const attachment = await this.client.call('attachments.add_path', {
      path: resolve(chat.info?.cwd ?? this.spec.paneCwd, path.replace(/^~(?=\/)/, homedir())),
    })
    chat.attachments.push(attachment)
    this.draw()
  }

  async command(line: string) {
    const verb = line.split(/\s/, 1)[0] ?? ''
    const args = line.slice(verb.length).trim()
    switch (verb) {
      case '/model':
        this.results = null
        return modelCommand(this.client, this.chat, args)
      case '/theme':
        return this.colors.command(args)
      case '/skin':
        this.chat.transcript.note('system', await this.colors.skinCommand(args))
        return
      case '/reasoning': {
        if (args === 'hide' || args === 'show') {
          savePreference(this.spec.home, { thoughts: args === 'show' })
          this.showReasoning = args === 'show'
        } else if (args === 'full' || args === 'clamp') {
          savePreference(this.spec.home, { reasoningFull: args === 'full' })
          this.reasoningFull = args === 'full'
        } else if (args && args !== 'status') return effortCommand(this.client, this.chat, args)
        const state = !this.showReasoning ? 'hidden' : this.reasoningFull ? 'expanded' : 'collapsed'
        this.chat.transcript.note(
          'system',
          'Reasoning · ' + (currentEffort(this.chat) ?? 'default') + ' · ' + state,
        )
        return
      }
      case '/effort':
        this.results = null
        return effortCommand(this.client, this.chat, args)
      case '/q':
      case '/quit':
      case '/exit':
        return this.close()
      case '/ps':
      case '/agents':
        await this.chat.activity.load(this.client, this.chat.id)
        if (!this.chat.activity.delegations.size && !this.chat.activity.processes.size)
          this.chat.transcript.note('system', 'No background work in this conversation.')
        return
      case '/chart': {
        if (this.spec.charts === 'off')
          throw new Error('Job charts are disabled in hermes-tern/settings.json.')
        const { id, activity } = this.chat
        const candidates = [...activity.processes.values()].filter(job => job.output.tail)
        const job = args ? activity.processes.get(args) : candidates.length === 1 ? candidates[0] : undefined
        if (!job?.output.tail) throw new Error('Use /chart with a process ID from /ps that has output.')
        return activity.charts.request(this.client, id, job)
      }
      case '/details':
        this.progress =
          args === 'off' || args === 'none' ? 'off' : args === 'all' || args === 'verbose' ? 'verbose' : ''
        return
      case '/redraw':
        this.draw()
        return
      case '/clear':
      case '/new':
        return this.open(null)
      case '/sessions':
      case '/search':
        return this.search(args)
      case '/prs': {
        const { reviews, info } = this.chat
        if (!reviews.entries.length) {
          this.chat.transcript.note('system', 'No pull requests linked to this conversation.')
          return
        }
        const matches = reviews.entries.filter(
          item =>
            item.label.toLowerCase() === args.toLowerCase() ||
            item.label.endsWith('#' + args.replace(/^#/, '')),
        )
        if (args && matches.length !== 1) throw new Error('Choose one linked PR with /prs owner/repo#number.')
        return reviews.open(this.spec, info?.cwd ?? this.spec.paneCwd, matches[0])
      }
      case '/image':
      case '/attach':
        if (!args) throw new Error('Usage: /attach path')
        return this.attachPath(args)
      case '/queue':
      case '/steer':
      case '/interrupt':
        this.mode = verb === '/queue' ? 'queue' : verb === '/steer' ? 'steer' : 'interrupt'
        return
      case '/stop':
        return this.stop()
      case '/older':
        return this.older()
      case '/resume':
        if (!args) return this.search('')
        break
    }
    const reply = await this.client.call('commands.run', {
      session: this.chat.id,
      request: newRequestId(),
      line,
    })
    if (verb.toLowerCase() === '/autoprune') this.checkDisk()
    if (reply.session) await this.open(reply.session)
    if (reply.output) this.chat.transcript.note('panel', reply.output)
    if (verb === '/help')
      this.chat.transcript.note(
        'panel',
        '**Tern** · /model · /effort · /theme · /skin · /reasoning · /sessions [search] · /older · /attach path · /queue · /steer · /interrupt · /stop · /new · /quit',
      )
  }

  async stop() {
    const { id, turn } = this.chat
    if (turn) await this.client.call('turn.interrupt', { session: id, turn })
  }

  async answer(form: Questions, answer: Answer | null) {
    if (this.chat.form !== form || !answer) return
    await this.client.call('turn.respond', { session: this.chat.id, prompt: form.prompt.id, answer })
  }

  async withdraw(input: QueuedInput, action: 'edit' | 'remove' | 'steer') {
    const chat = this.chat
    if (action === 'steer' && (chat.form || chat.draft.text || chat.attachments.length)) return
    if (action === 'steer' && (input.attachments.length || input.text.startsWith('/'))) {
      throw new Error('Prompts with attachments or skills need a separate turn. This prompt stays queued.')
    }
    if (!(await chat.withdraw(this.client, input, action !== 'remove'))) {
      throw new Error('This prompt has already started or was removed.')
    }
    if (action === 'steer' && !chat.form && chat.draft.text === input.text) await this.submit('steer')
  }

  async submit(mode = this.mode) {
    const chat = this.chat
    if (chat.form) return this.answer(chat.form, chat.form.next())
    if (!chat.draft.text.trim() && !chat.attachments.length) return
    const text = chat.draft.take()
    const word = text.slice(1).split(/\s/, 1)[0]?.toLowerCase()
    const skill = text.startsWith('/') && this.items.find(item => item.key === word)?.skill === true
    if (text.startsWith('/') && !skill) {
      try {
        return await this.command(text)
      } catch (error) {
        if (chat === this.chat && !chat.draft.text) chat.draft.set(text)
        throw error
      }
    }
    const request = newRequestId()
    chat.transcript.submit(request, text)
    this.draw()
    await this.deliver(chat, {
      session: chat.id,
      request,
      text,
      mode: skill && mode === 'steer' ? 'queue' : mode,
      skill,
      attachments: chat.attachments.map(item => item.id),
      create: chat.header ? null : chat.create,
    })
  }

  private async deliver(chat: Conversation, input: Send) {
    const { request, text } = input
    try {
      const sent = await this.client.call('turn.send', input)
      chat.unconfirmed = null
      if (sent.status === 'redirected') chat.transcript.redirected(request, sent.turn)
      else if (sent.status !== 'started') chat.transcript.retract(request)
      chat.attachments.length = 0
    } catch (error) {
      if (error instanceof RpcError && error.kind === 'disconnected') {
        // The gateway may have admitted the request before its reply was lost. Its ledger
        // accepts a retry with this exact identity and payload, even after a restart.
        chat.unconfirmed = input
        this.online = false
        throw error
      }
      chat.unconfirmed = null
      chat.transcript.retract(request)
      if (!chat.draft.text) chat.draft.set(text)
      throw error
    }
  }

  async run(action: () => Promise<void>) {
    if (!this.online || this.working || this.closed) return
    this.working = true
    this.error = ''
    try {
      await action()
    } catch (error) {
      this.report(error)
    } finally {
      this.working = false
      this.draw()
    }
  }

  key(key: Key): Promise<void> | void {
    const { form, draft, turn } = this.chat
    if (key.ctrl && key.name === 'c') {
      if (turn) return this.run(() => this.stop())
      if (draft.text) {
        draft.set('')
        this.draw()
        return
      }
      return this.close()
    }
    if (key.ctrl && key.name === 'd' && !draft.text && !form) return this.close()
    if (!this.online || this.working) return
    const preview = this.colors.preview
    if (preview) {
      if (key.name === 'enter') return this.run(() => this.colors.command(preview))
      if (key.name === 'escape') this.colors.select(undefined)
      if (key.name === 'up' || key.name === 'down') {
        const index = THEMES.findIndex(theme => theme.id === preview)
        this.colors.select(THEMES[(index + (key.name === 'up' ? -1 : 1) + THEMES.length) % THEMES.length]?.id)
      }
      this.draw()
      return
    }
    if (!form && key.alt && !key.ctrl && !key.meta) {
      const oldest = this.chat.queue[0]
      if (key.name === 'up' && oldest) return this.run(() => this.withdraw(oldest, 'edit'))
      if (key.name === 'enter' && turn) {
        if (!draft.text && !this.chat.attachments.length && oldest)
          return this.run(() => this.withdraw(oldest, 'steer'))
        return this.run(() => this.submit('steer'))
      }
      if (key.name === 'p') return this.run(() => this.command('/prs'))
      if (key.name === 'j' || key.name === 'a')
        return this.run(() => this.command(key.name === 'j' ? '/ps' : '/agents'))
    }
    if (!form && key.shift && key.name === 'tab')
      return this.run(() => effortCommand(this.client, this.chat, '', true))
    const choices = this.suggestions
    if (choices.length) {
      if (key.name === 'escape') {
        this.hiddenPalette = draft.text
        this.draw()
        return
      }
      if (key.name === 'up' || key.name === 'down') {
        this.selectedIndex = (this.selected + (key.name === 'up' ? -1 : 1) + choices.length) % choices.length
        this.previousQuery = draft.text
        this.draw()
        return
      }
      const selected = choices[this.selected]
      if (selected && key.name === 'tab') return this.complete(selected.name)
    }
    if (key.name === 'escape') {
      if (this.chat.picker) {
        this.chat.picker = null
        this.draw()
        return
      }
      if (this.results) {
        this.results = null
        this.draw()
        return
      }
      if (form) return this.run(() => this.answer(form, form.cancel()))
      return this.run(() => this.stop())
    }
    if (form?.prompt.kind === 'approval') {
      const choice = form.prompt.choices[Number(key.text) - 1]
      if (choice) return this.run(() => this.answer(form, form.approve(choice)))
      return
    }
    if ((form?.editor ?? draft).key(key) === 'submit') return this.run(() => this.submit())
    this.draw()
  }
}
