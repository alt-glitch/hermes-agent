/** /skin is a Desktop action. Even an unknown palette must stay out of the model prompt. */
import type { Services } from '../app/services'
import { appearancePrefs, profileSkin, skinChanges, skinChoices } from '../profiles/appearance'
import type { Command } from '@hermes/wire'
import type { SlashRow } from './slash'

const aliases = new Map([
  ['ares', 'ember'],
  ['default', 'nous'],
  ['gold', 'classic'],
  ['hermes', 'classic'],
  ['nous-light', 'nous'],
])

type Prefs = Readonly<Record<string, string>>

export const skinRows = (prefs: Prefs, profile: string, query: string, command: Command): SlashRow[] => {
  const selected = profileSkin(prefs, profile)
  const options = [
    { name: 'list', label: 'Show available desktop themes' },
    { name: 'next', label: 'Cycle to the next desktop theme' },
    ...skinChoices(prefs),
  ]
  return options
    .filter(item => item.name.toLowerCase().startsWith(query.trim().toLowerCase()))
    .map(({ name, label }) => ({
      name: 'skin ' + name,
      description: label + (name === selected ? ' (current)' : ''),
      group: 'Desktop themes',
      command,
    }))
}

export const skinCommand = async (services: Services, profile: string, input: string) => {
  const owner = services.backends.connection === 'local' ? profile : 'default'
  const current = services.prefs.get()
  const prefs = appearancePrefs(current, services.kv)
  const choices = skinChoices(prefs)
  const selected = profileSkin(prefs, owner)
  const arg = input.trim().toLowerCase()
  const name = aliases.get(arg) ?? arg
  const notice = (message: string, kind: 'info' | 'error' = 'info') =>
    services.toasts.show({ id: 'desktop-skin', kind, message })
  if (['list', 'ls', 'status'].includes(arg)) {
    const rows = choices.map(item => (item.name === selected ? '* ' + item.name : item.name))
    notice('Desktop themes: ' + rows.join(', ') + '\nUse /skin <name>, or /skin to cycle.')
    return
  }
  const index = Math.max(
    0,
    choices.findIndex(item => item.name === selected),
  )
  const chosen =
    !name || name === 'next'
      ? choices[(index + 1) % choices.length]
      : choices.find(item => item.name.toLowerCase() === name || item.label.toLowerCase() === arg)
  if (!chosen) {
    notice(
      'Unknown desktop theme: ' + input + '\nAvailable: ' + choices.map(item => item.name).join(', '),
      'error',
    )
    return
  }
  const changes = skinChanges(prefs, owner, chosen.name)
  try {
    await services.writePrefs(
      changes,
      Object.fromEntries(Object.keys(changes).map(key => [key, current[key] ?? null])),
    )
    notice('Desktop theme switched to ' + chosen.label + '.')
  } catch (error) {
    notice(error instanceof Error ? error.message : String(error), 'error')
  }
}
