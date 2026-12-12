/** The directory and sidebar file agents through the same profile write.
 * A stale membership must not replace edits from another window. */
import type { AgentSection, Profile } from '@hermes/wire'
import { useId, useMemo, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { DialogFrame } from '../menus/dialogs'
import { runAction } from '../menus/session-actions'
import { rosterSections, sectionsKey } from './section-model'

export const useRosterSections = () => {
  const { backends, profiles, prefs, kv } = useServices()
  const key = sectionsKey(backends.connection)
  const raw = useStore(prefs, values => values[key])
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  // Main's plugin used localStorage. Keep it readable until the first edit.
  return useMemo(() => rosterSections(raw ?? kv.get(key), list), [raw, kv, key, list])
}

export const useAgentSections = () => {
  const services = useServices()
  const { t, profiles, backends, prefs, writePrefs } = services
  const key = sectionsKey(backends.connection)
  const saved = useStore(prefs, values => values[key] ?? null)
  const sections = useRosterSections()
  const [creating, setCreating] = useState<{ agent?: Profile | undefined } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const id = useId()
  const create = (agent?: Profile) => {
    setError(null)
    setCreating({ agent })
  }
  const move = async (profile: Profile, target: AgentSection | null) => {
    if (busy || profile.section?.id === target?.id) return
    setBusy(true)
    await runAction(services, 'plugins.hermesBots.sections.moveTo', async () => {
      try {
        const client = await backends.client()
        await client.call('profiles.update', {
          name: profile.name,
          revision: profile.revision,
          section: target ?? { id: '', name: '' },
        })
      } finally {
        await profiles.load(backends.home())
      }
    })
    setBusy(false)
  }
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const name = String(new FormData(event.currentTarget).get('name') ?? '').trim()
    if (!name || !creating || busy) return
    const section = { id: 'sec-' + crypto.randomUUID(), name }
    setBusy(true)
    try {
      await writePrefs({ [key]: JSON.stringify([...sections, section]) }, { [key]: saved })
      // The heading is durable. A rejected assignment can be retried without
      // asking the user to create a second heading with the same name.
      setCreating(null)
      if (creating.agent) await move(creating.agent, section)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    } finally {
      setBusy(false)
    }
  }
  const dialog = creating && (
    <DialogFrame
      open
      onOpenChange={open => !open && !busy && setCreating(null)}
      title={t.t('features.agentDirectory.sectionDialog.title')}
      description={t.t('features.agentDirectory.sectionDialog.helper')}
    >
      <form className="agent-section-form" onSubmit={event => void submit(event)}>
        <label htmlFor={id}>{t.t('features.agentDirectory.sectionDialog.name')}</label>
        <input id={id} name="name" className="app-dialog-input" required disabled={busy} pattern=".*\S.*" />
        {error && (
          <div className="app-dialog-error" role="alert">
            {error}
          </div>
        )}
        <div className="app-dialog-footer">
          <button
            type="button"
            className="app-dialog-button"
            disabled={busy}
            onClick={() => setCreating(null)}
          >
            {t.t('common.cancel')}
          </button>
          <button className="app-dialog-button" type="submit" data-variant="primary" disabled={busy}>
            {t.t('features.agentDirectory.sectionDialog.create')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
  return { sections, create, move, busy, dialog }
}
