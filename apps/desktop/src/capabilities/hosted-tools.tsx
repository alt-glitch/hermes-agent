/** A disabled tool may come from the member or the organization. Never write organization settings. */
import type { ConnectorInfo, ConnectorPolicy, ConnectorTools, WireClient } from '@hermes/wire'
import { useCallback, useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Switch } from '../ui/switch'
import { useInventory } from './inventory'

/** One app's tool policy for this profile, read and written through the client that listed the app; a write
 *  carries the revision it was made against, so a change made elsewhere meanwhile is refused, not overwritten. */
export const useConnectorPolicy = (
  profile: string,
  app: ConnectorInfo,
  client: WireClient,
  refresh: () => Promise<void>,
) => {
  const { t } = useServices()
  const load = useCallback(
    async (current: WireClient) => {
      if (current !== client) throw new Error(t.t('connectorsPage.page.refreshFailed'))
      return current.call('connectors.tools', { connector: app.slug })
    },
    [client, app.slug, t],
  )
  const policy = useInventory(profile, load)
  const save = async (rules: ConnectorTools, change: ConnectorPolicy['change']) => {
    const ok = await policy.write(target => {
      if (target !== client) throw new Error(t.t('connectorsPage.page.writeFailed'))
      return target.call('connectors.policy.set', { connector: app.slug, revision: rules.revision, change })
    })
    if (ok) await refresh()
    return ok
  }
  return { policy, save }
}

export type ConnectorPolicyControl = ReturnType<typeof useConnectorPolicy>

interface Props {
  readonly app: ConnectorInfo
  readonly control: ConnectorPolicyControl
}

/** Every tool of the app with its own switch (main's tools page), saved together. */
export const HostedTools = ({ app, control }: Props) => {
  const { t } = useServices()
  const { policy } = control
  const [draft, setDraft] = useState<{ before: ConnectorTools; off: Set<string> } | null>(null)
  const [search, setSearch] = useState('')
  const current = policy.value
  const rules = draft?.before ?? current
  const off = draft?.off ?? new Set(rules?.tools.filter(tool => tool.disabled).map(tool => tool.slug))
  const stale = draft !== null && draft.before.revision !== current?.revision
  const save = async (change: ConnectorPolicy['change']) => {
    if (!rules || stale) return
    if (await control.save(rules, change)) setDraft(null)
  }
  const needle = search.trim().toLowerCase()
  return (
    <section className="grid gap-2 border-t border-border pt-3 text-xs">
      {policy.error && (
        <p role="alert" className="cap-error">
          {policy.error}
          <Button variant="textStrong" onClick={() => void policy.refresh()}>
            {t.t('common.retry')}
          </Button>
        </p>
      )}
      {!rules && !policy.error && <p>{t.t('connectorsPage.tools.loading')}</p>}
      {rules && (
        <>
          {rules.locked ? (
            <p>{t.t('connectorsPage.card.state.offByYourOrganisation')}</p>
          ) : !rules.enabled ? (
            <p>{t.t('connectorsPage.dialog.rulesAppOff', { name: app.name })}</p>
          ) : (
            <>
              <input
                type="search"
                className="rounded border border-border p-2"
                value={search}
                onChange={event => setSearch(event.currentTarget.value)}
                aria-label={t.t('connectorsPage.tools.toolList', { name: app.name })}
                placeholder={t.t('connectors.search')}
              />
              <div className="max-h-[30vh] overflow-auto">
                {rules.tools
                  .filter(tool =>
                    [tool.name, tool.description, tool.slug, tool.facet].some(text =>
                      text.toLowerCase().includes(needle),
                    ),
                  )
                  .map(tool => (
                    <div key={tool.slug} className="cap-tool">
                      <div className="wrap-anywhere">
                        <strong>{tool.name}</strong> ·{' '}
                        {tool.locked ? t.t('connectorsPage.tools.lockedHint') : tool.facet}
                        <div>{tool.description}</div>
                      </div>
                      <Switch
                        aria-label={tool.name}
                        checked={!tool.locked && !off.has(tool.slug)}
                        disabled={policy.disabled || stale || tool.locked}
                        onCheckedChange={enabled => {
                          const next = new Set(off)
                          if (enabled) next.delete(tool.slug)
                          else next.add(tool.slug)
                          setDraft({ before: rules, off: next })
                        }}
                      />
                    </div>
                  ))}
              </div>
              {stale && <p role="alert">{t.t('connectorsPage.tools.conflictTitle')}</p>}
              {draft && (
                <div className="flex justify-end gap-2">
                  <Button variant="outline" disabled={policy.disabled} onClick={() => setDraft(null)}>
                    {t.t('connectorsPage.tools.discard')}
                  </Button>
                  <Button
                    data-save-connector-tools
                    disabled={policy.disabled || stale}
                    onClick={() => void save({ kind: 'tools', disabled: [...off] })}
                  >
                    {t.t('connectorsPage.tools.save')}
                  </Button>
                </div>
              )}
            </>
          )}
        </>
      )}
    </section>
  )
}
