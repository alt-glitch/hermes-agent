import { parseArgs } from 'node:util'
import type { ModelChoice, WireClient } from '@hermes/wire'
import type { Conversation } from './conversation'

interface Change {
  readonly model?: ModelChoice
  readonly reasoning?: string
}

export interface Picker {
  readonly kind: 'model' | 'effort'
  readonly global: boolean
  readonly choices: readonly { label: string; selected: boolean; change: Change }[]
  offset: number
}

const currentModel = (chat: Conversation) => ({
  model: chat.header?.model || chat.info?.model || '',
  provider: chat.header?.provider || chat.info?.provider || '',
})

export function currentEffort(chat: Conversation) {
  if (chat.header?.reasoning) return chat.header.reasoning
  const { model, provider } = currentModel(chat)
  if (chat.info?.model !== model || chat.info.provider !== provider) return null
  return chat.info?.reasoning ?? null
}

function level(value: string) {
  return ['off', 'false', 'disabled'].includes(value) ? 'none' : value
}

async function efforts(client: WireClient, chat: Conversation) {
  const { model, provider } = currentModel(chat)
  if (chat.info?.model === model && chat.info.provider === provider) return chat.info.reasoning_levels
  // A viewer can switch the next model while the active turn still holds the old one.
  const catalog = await client.call('models.list')
  return (
    catalog.providers.find(p => p.id === provider)?.models.find(m => m.id === model)?.reasoning_levels ?? []
  )
}

/** An empty pane owns its launch options. Only a stored chat can accept sessions.update. */
export async function changeModel(client: WireClient, chat: Conversation, change: Change, global: boolean) {
  const { model, reasoning } = change
  const session = chat.id
  const header = chat.header
  const current = currentModel(chat)
  const switched = model && (model.model !== current.model || model.provider !== current.provider)
  if (global && reasoning === 'inherit') throw new Error('Use /effort inherit for this conversation.')
  if (header) {
    const updated = await client.call('sessions.update', { session, ...change })
    if (chat.header === header) chat.header = updated
  } else {
    const previous = switched ? null : (chat.create.reasoning ?? null)
    const create = {
      ...chat.create,
      ...(model && { model }),
      reasoning: reasoning === 'inherit' ? null : (reasoning ?? previous),
    }
    const info = await client.call('session.info', { session, create })
    if (chat.header) throw new Error('The conversation started. Choose again for the next turn.')
    chat.create = create
    chat.info = info
  }
  chat.picker = null
  const label = model ? model.model + ' · ' + model.provider : 'Reasoning'
  chat.transcript.note('system', [label, reasoning].filter(Boolean).join(' · ') + ' from the next turn.')
  if (global) {
    try {
      if (model) await client.call('models.set_default', { choice: model })
      if (reasoning) {
        // An existing model override wins over the agent setting, even when false.
        const key = 'model.reasoning_effort'
        const { values, revision } = await client.call('config.get', { keys: [key] })
        const target = values[key] === undefined || values[key] === null ? 'agent.reasoning_effort' : key
        await client.call('config.set', { changes: { [target]: reasoning }, revision })
      }
      chat.transcript.note('system', 'Saved as the default for new conversations.')
    } catch (error) {
      chat.transcript.note('error', 'Conversation changed, but saving the default failed. ' + String(error))
    }
  }
  if (header && !chat.turn) {
    const confirmed = chat.header
    try {
      const info = await client.call('session.info', { session })
      if (chat.header === confirmed) chat.info = info
    } catch (error) {
      chat.transcript.note('warn', 'Could not refresh the session settings. ' + String(error))
    }
  }
}

export async function modelCommand(client: WireClient, chat: Conversation, args: string) {
  const { values, positionals } = parseArgs({
    args: args ? args.split(/\s+/) : [],
    options: {
      global: { type: 'boolean' },
      session: { type: 'boolean' },
      'tui-session': { type: 'boolean' },
      provider: { type: 'string' },
      reasoning: { type: 'string' },
    },
    allowPositionals: true,
  })
  const model = positionals[0]
  if (
    positionals.length > 1 ||
    (values.global && (values.session || values['tui-session'])) ||
    (!model && values.reasoning !== undefined)
  )
    throw new Error('Use /model [id] [--provider name] [--reasoning level] [--session | --global].')
  const global = values.global ?? false
  const current = currentModel(chat)
  const { providers, current: fallback } = await client.call('models.list')
  const offered = providers.filter(p => p.configured || p.id === current.provider)
  const named = values.provider
  const source = offered.find(p => named !== undefined && (p.id === named || p.aliases.includes(named)))
  if (named !== undefined && !source) throw new Error('Choose a configured provider with /model.')
  if (model) {
    const provider = source?.id || current.provider || fallback?.provider
    if (!provider) throw new Error('Supply --provider with a configured provider.')
    return changeModel(
      client,
      chat,
      {
        model: { model, provider },
        ...(values.reasoning !== undefined && { reasoning: level(values.reasoning) }),
      },
      global,
    )
  }
  const choices = (source ? [source] : offered).flatMap(provider =>
    provider.models.map(item => ({
      label: item.id + ' · ' + provider.name,
      selected: current.model === item.id && current.provider === provider.id,
      change: { model: { provider: provider.id, model: item.id } },
    })),
  )
  if (!choices.length) throw new Error('No listed models. Use /model id --provider name.')
  chat.picker = { kind: 'model', global, choices, offset: 0 }
}

export async function effortCommand(client: WireClient, chat: Conversation, args: string, cycle = false) {
  const words = args.toLowerCase().split(/\s+/).filter(Boolean)
  const global = words.includes('--global') || words.includes('default')
  const levels = await efforts(client, chat)
  const current = currentEffort(chat)
  const options = words.filter(word => !['--global', '--session', 'default'].includes(word))
  if (options.length > 1 || (global && words.includes('--session')))
    throw new Error('Use /effort [level] [--session | --global].')
  if (options[0]) {
    const reasoning = level(options[0])
    if (levels.includes(reasoning) || (!global && reasoning === 'inherit'))
      return changeModel(client, chat, { reasoning }, global)
    throw new Error('Choose an available level with /effort.')
  }
  if (!levels.length) throw new Error('No reasoning options for this model.')
  if (cycle) {
    const next = levels[(levels.indexOf(current ?? 'medium') + 1) % levels.length]
    if (next) await changeModel(client, chat, { reasoning: next }, false)
    return
  }
  const values = global ? levels : [...levels, 'inherit']
  const choices = values.map(reasoning => ({
    label: reasoning === 'inherit' ? 'Use profile default' : reasoning,
    selected: current === reasoning,
    change: { reasoning },
  }))
  chat.picker = { kind: 'effort', global, choices, offset: 0 }
}
