/** @jsxImportSource @stencil-hq/tern */
import type { Row } from '@hermes/terminal-model/transcript'
import { field, isJsonArray, type Json } from '@hermes/wire'
import type { EditEvent, SendEvent, ViewInput } from '@stencil-hq/tern'
import { changeModel, currentEffort } from './model'
import type { Pane } from './pane'
import { THEMES } from './theme'
import { activity } from './activity'
import { replyParts } from './replyParts'
import type { Questions } from './questions'

function message(row: Row, { progress, showReasoning, reasoningFull }: Pane) {
  if (row.kind === 'user')
    return (
      <message key={'message-' + row.id} author="You" side="end" tone={row.pending ? 'pending' : 'user'}>
        <text>{row.text}</text>
      </message>
    )
  if (row.kind === 'note')
    return row.tone === 'panel' ? (
      <md key={'message-' + row.id}>{row.text}</md>
    ) : (
      <text
        key={'message-' + row.id}
        tone={row.tone === 'error' ? 'error' : row.tone === 'warn' ? 'warning' : 'muted'}
      >
        {row.text}
      </text>
    )
  return (
    <message key={'message-' + row.id} author="Hermes">
      {showReasoning && row.reasoning !== '' && (
        <card head="Reasoning" collapsible collapsed={!reasoningFull} icon="bulb">
          <md>{row.reasoning}</md>
        </card>
      )}
      {row.text !== '' &&
        replyParts(row.text, !row.stored).map((part, index, parts) =>
          part.kind === 'media' ? (
            <media key={'media-' + index} path={part.path} />
          ) : (
            <md key={'md-' + index} stream={!row.stored && index === parts.length - 1}>
              {part.text}
            </md>
          ),
        )}
      {row.tools.map(tool =>
        progress === 'off' && tool.status !== 'error' ? null : (
          <tool
            key={'call-' + tool.call}
            name={tool.name}
            status={tool.status}
            collapsible
            collapsed={progress !== 'verbose' && tool.status === 'done'}
            note={tool.progress}
          >
            {tool.args !== '' && <code lang="json">{tool.args}</code>}
            {tool.result !== null && <code>{tool.result}</code>}
          </tool>
        ),
      )}
      {row.interrupted && <text tone="warning">Interrupted</text>}
    </message>
  )
}

function question(app: Pane, form: Questions) {
  const prompt = form.prompt
  const cancel = (
    <button onClick={() => app.run(() => app.answer(form, form.cancel()))} keys={['esc']}>
      Cancel
    </button>
  )
  switch (prompt.kind) {
    case 'approval':
      return (
        <card key={'prompt-' + prompt.id} icon="shield" tone="warning" head={prompt.title}>
          <code>{prompt.detail}</code>
          <row>
            {prompt.choices.map((choice, index) => (
              <button
                key={choice}
                keys={[String(index + 1)]}
                onClick={() => app.run(() => app.answer(form, form.approve(choice)))}
              >
                {choice}
              </button>
            ))}
          </row>
        </card>
      )
    case 'secret':
      return (
        <card key={'prompt-' + prompt.id} icon="lock" head={prompt.name} end={cancel}>
          <text>{prompt.description}</text>
        </card>
      )
    case 'clarify':
      return (
        <card
          key={'prompt-' + prompt.id}
          icon="help"
          head={form.current?.question ?? 'Question'}
          meta={String(form.index + 1) + ' / ' + prompt.questions.length}
          end={cancel}
        >
          {form.current?.choices.map((choice, index) => (
            <button
              key={'answer-' + index}
              on={form.selected.has(choice)}
              onClick={() => app.run(() => app.answer(form, form.pick(choice)))}
            >
              {choice}
            </button>
          ))}
        </card>
      )
  }
}

function editor(app: Pane) {
  const { draft, form } = app.chat
  if (form?.prompt.kind === 'approval') return null
  const composer = form?.editor ?? draft
  const locked = app.working || !app.online
  const props = {
    text: composer.text,
    cursor: composer.cursor,
    ...(composer.anchor === undefined ? {} : { anchor: composer.anchor }),
    sendable: !locked,
    typeahead: locked,
    onEdit: (event: EditEvent) => {
      if (!locked) {
        composer.edit(event)
        app.draw()
      }
    },
    onUndo: () => {
      if (!locked) {
        composer.undo()
        app.draw()
      }
    },
    onSend: (event: SendEvent) =>
      app.run(() => {
        if ((app.chat.form?.editor ?? app.chat.draft) !== composer) return Promise.resolve()
        composer.set(event.text)
        return app.submit()
      }),
  }
  if (form?.prompt.kind === 'secret')
    return <input key={'secret-' + form.prompt.id} secret {...props} placeholder="Enter securely" />
  return (
    <editor
      key={form ? 'answer-' + form.prompt.id : 'draft'}
      {...props}
      decor={composer.decor}
      maxLines={12}
      placeholder={
        form
          ? 'Type an answer or press Enter to skip'
          : app.chat.turn
            ? 'Send while running · ' + app.mode
            : 'Message Hermes or type /help'
      }
    />
  )
}

function value(data: Json | undefined, key: string) {
  const item = field(data, key)
  return typeof item === 'string' ? item : ''
}

function lines(data: Json | undefined) {
  return isJsonArray(data) ? data.filter(line => typeof line === 'string').join('\n') : ''
}

function links(app: Pane) {
  const { reviews, info } = app.chat
  if (!reviews.entries.length) return null
  return (
    <card key="links" head="Pull requests" icon="pull" collapsible>
      {reviews.entries.map(item => {
        const { url, label, guide } = item
        const stops = field(guide, 'stops')
        return (
          <col key={url}>
            <text spans={[{ t: label, href: url }]} />
            <button
              onClick={() => app.run(() => reviews.open(app.spec, info?.cwd ?? app.spec.paneCwd, item))}
            >
              Open in Tern
            </button>
            {guide && <md>{value(guide, 'summary')}</md>}
            {isJsonArray(stops) &&
              stops.map((stop, index) => (
                <card key={'stop-' + index} collapsible collapsed head={value(stop, 'title')}>
                  <code>{lines(field(stop, 'files'))}</code>
                  <md>{value(stop, 'notes')}</md>
                  <text>{lines(field(stop, 'questions'))}</text>
                </card>
              ))}
          </col>
        )
      })}
    </card>
  )
}

function modelPicker(app: Pane) {
  const { chat } = app
  const { picker } = chat
  if (!picker) return null
  const { choices, kind, offset, global } = picker
  const page = 6
  const title = kind === 'model' ? 'Model' : 'Reasoning effort'
  const move = (next: number) => {
    picker.offset = next
    app.draw()
  }
  return (
    <card
      key={kind + '-picker'}
      head={title}
      meta={global ? 'Also save as default' : 'This conversation'}
      end={
        <button
          keys={['esc']}
          onClick={() => {
            chat.picker = null
            app.draw()
          }}
        >
          Close
        </button>
      }
    >
      {choices.slice(offset, offset + page).map(({ label, selected, change }, index) => (
        <button
          key={'pick-' + (offset + index)}
          on={selected}
          onClick={() =>
            app.run(async () => {
              if (app.chat === chat && chat.picker === picker)
                await changeModel(app.client, chat, change, global)
            })
          }
        >
          {label}
        </button>
      ))}
      {offset > 0 && <button onClick={() => move(offset - page)}>Previous</button>}
      {offset + page < choices.length && <button onClick={() => move(offset + page)}>More</button>}
    </card>
  )
}

export function view(app: Pane): ViewInput {
  const { chat, results } = app
  const { form, info, header } = chat
  const rows = chat.transcript.rows()
  const choices = results && (
    <card
      key="sessions"
      icon="history"
      head={results.query || 'Sessions'}
      end={
        <button
          keys={['esc']}
          onClick={() => {
            app.results = null
            app.draw()
          }}
        >
          Close
        </button>
      }
    >
      {!results.page.rows.length && <text tone="muted">No sessions found</text>}
      {results.page.rows.map(({ session, live }) => (
        <button
          key={'session-' + session.id}
          icon={live ? 'activity' : 'message'}
          onClick={() => app.run(() => app.open(session.id))}
        >
          {session.title || session.preview || session.id}
        </button>
      ))}
      {results.page.next && (
        <button onClick={() => app.run(() => app.search(results.query, results.page.next))}>More</button>
      )}
    </card>
  )
  const { colors } = app
  const preview = colors.preview
  const select = (item?: string) => {
    colors.select(item)
    app.draw()
  }
  const use = (item?: string) => {
    if (colors.preview && item) return app.run(() => colors.command(item))
    return
  }
  return {
    layer: preview && (
      <picker
        title="Theme"
        items={THEMES}
        current={[colors.mode]}
        selected={preview}
        actions={[
          { id: 'cancel', keys: ['esc'], label: 'Cancel' },
          { id: 'use', keys: ['enter'], label: 'Use', primary: true },
        ]}
        onAction={{
          cancel: () => select(),
          close: () => select(),
          use: () => use(colors.preview ?? undefined),
        }}
        onActivate={event => use(event.item)}
        onSelect={event => select(event.item)}
      />
    ),
    main: [
      chat.older && (
        <button key="older" icon="history" onClick={() => app.run(() => app.older())}>
          Earlier messages
        </button>
      ),
      !rows.length && (
        <card key="intro" head={header?.title ?? 'Hermes'} meta={info?.cwd ?? app.spec.paneCwd}>
          <text tone="muted">Use /attach to add a file or /sessions to resume a conversation.</text>
        </card>
      ),
      rows.map(row => message(row, app)),
      activity(app),
      links(app),
    ],
    dock: [
      results && choices,
      !form && modelPicker(app),
      !form && app.reminder.hint && (
        <text key="low-disk" tone="warning">
          {app.reminder.hint}
        </text>
      ),
      app.error !== '' && (
        <text key="error" tone="error">
          {app.error}
        </text>
      ),
      chat.queue.map(input => (
        <row key={'queued-' + input.request}>
          <text tone="pending">{input.text}</text>
          <button onClick={() => app.run(() => app.withdraw(input, 'edit'))}>Edit</button>
          {chat.turn &&
            !chat.draft.text &&
            !chat.attachments.length &&
            !input.attachments.length &&
            !input.text.startsWith('/') && (
              <button onClick={() => app.run(() => app.withdraw(input, 'steer'))}>Steer</button>
            )}
          <button icon="x" onClick={() => app.run(() => app.withdraw(input, 'remove'))}>
            Remove
          </button>
        </row>
      )),
      chat.attachments.map((attachment, index) => (
        <attachment
          key={'file-' + index}
          name={attachment.name}
          mime={attachment.mime}
          removable
          onAction={{
            remove: () => {
              chat.attachments.splice(index, 1)
              app.draw()
            },
          }}
        />
      )),
      app.suggestions.map((item, index) => (
        <row key={'choice-' + index}>
          <button on={index === app.selected} onClick={() => app.complete(item.name)}>
            {item.name}
          </button>
          <text tone="muted">{item.description}</text>
        </row>
      )),
      form && question(app, form),
      editor(app),
      <row key="actions">
        <button icon="plus" onClick={() => app.run(() => app.open(null))}>
          New
        </button>
        <button icon="history" onClick={() => app.run(() => app.search(''))}>
          Sessions
        </button>
        {chat.turn && (
          <button icon="stop" onClick={() => app.run(() => app.stop())}>
            Stop
          </button>
        )}
        {form?.prompt.kind !== 'approval' && (
          <button
            icon="send"
            variant="primary"
            busy={app.working}
            disabled={!app.online}
            onClick={() => app.run(() => app.submit())}
          >
            {form ? 'Answer' : chat.turn ? app.mode : 'Send'}
          </button>
        )}
      </row>,
      <status key="status">
        <seg icon="activity">{app.online ? chat.phase : 'Connecting…'}</seg>
        <seg icon="cpu">{header?.model || info?.model || ''}</seg>
        {currentEffort(chat) && <seg>{currentEffort(chat)}</seg>}
        {header && (
          <seg side="right" icon="gauge">
            {header.usage.context_tokens.toLocaleString() + ' tokens'}
          </seg>
        )}
        <seg side="right" icon="folder">
          {info?.cwd ?? app.spec.paneCwd}
        </seg>
      </status>,
    ],
  }
}
