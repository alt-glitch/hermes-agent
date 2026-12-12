/** A disabled tool may come from the member or the organization. Never write organization settings. */
import type { ConnectorInfo, ConnectorPolicy, ConnectorTools, WireClient } from '@hermes/wire'
import { useCallback, useState } from 'react'
import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Switch } from '../ui/switch'
import { useInventory } from './inventory'

interface Props {
  readonly profile: string
  readonly app: ConnectorInfo
  readonly client: WireClient
  readonly refresh: () => Promise<void>
}

export const HostedTools = ({ profile, app, client, refresh }: Props) => {
  const { t } = useServices()
  const load = useCallback(
    async (current: WireClient) => {
      if (current !== client) throw new Error(t.t('connectorsPage.page.refreshFailed'))
      return current.call('connectors.tools', { connector: app.slug })
    },
    [client, app.slug, t],
  )
  const policy = useInventory(profile, load)
  const [draft, setDraft] = useState<{ before: ConnectorTools; off: Set<string> } | null>(null)
  const [search, setSearch] = useState('')
  const current = policy.value
  const rules = draft?.before ?? current
  const off = draft?.off ?? new Set(rules?.tools.filter(tool => tool.disabled).map(tool => tool.slug))
  const stale = draft !== null && draft.before.revision !== current?.revision
  const save = async (change: ConnectorPolicy['change']) => {
    if (!rules || stale) return
    const ok = await policy.write(target => {
      if (target !== client) throw new Error(t.t('connectorsPage.page.writeFailed'))
      return target.call('connectors.policy.set', { connector: app.slug, revision: rules.revision, change })
    })
    if (ok) {
      setDraft(null)
      await refresh()
    }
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
          <label className="flex items-center justify-between gap-3 font-semibold">
            {t.t('connectorsPage.dialog.appSwitch', { name: app.name })}
            <Switch
              checked={rules.enabled && !rules.locked}
              disabled={policy.disabled || !!draft || rules.locked}
              onCheckedChange={enabled => void save({ kind: 'connector', enabled })}
            />
          </label>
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
