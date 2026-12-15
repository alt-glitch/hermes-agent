import type { Toolset } from '@hermes/wire'
import { useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { Switch } from '../ui/switch'
import { Controls, order } from './controls'
import type { Inventory } from './inventory'
import { TerminalBackendPanel } from './terminal-backends'

// Keep adapter-only and internal rows out of Desktop's switch-all operation.
const hidden = new Set(['discord', 'discord_admin', 'yuanbao', 'context_engine', 'moa'])
export const visibleToolsets = (rows: readonly Toolset[]) => rows.filter(row => !hidden.has(row.name))

interface Props {
  readonly profile: string
  readonly catalog: Inventory<readonly Toolset[]>
  readonly needle: string
}

export const Tools = ({ profile, catalog, needle }: Props) => {
  const { t, backends } = useServices()
  const [sort, setSort] = useState('most')
  const [selected, select] = useState<string | null>(null)
  const [counts, setCounts] = useState<ReadonlyMap<string, number> | null>(null)
  // Keep the year of usage off the critical path of opening any other tab.
  useEffect(() => {
    let done = false
    const load = async () => {
      const client = await backends.client(profile)
      const summary = await client.call('usage.summary', { days: 365 })
      if (!done) setCounts(new Map(summary.tools.map(row => [row.name, row.count])))
    }
    void load().catch(() => {
      if (!done) setCounts(null)
    })
    return () => {
      done = true
    }
  }, [backends, profile])
  const rows = catalog.value
  if (rows === null) return null
  const shown = rows
    .filter(row =>
      [row.name, row.description, ...row.tools].some(term => term.toLowerCase().includes(needle)),
    )
    .map(row => ({
      name: row.name,
      description: row.description,
      enabled: row.enabled,
      tools: row.tools,
      usage:
        counts === null || !row.tools.length
          ? null
          : row.tools.reduce((sum, tool) => sum + (counts.get(tool) ?? 0), 0),
    }))
    .toSorted(order(sort))
  const change = (names: readonly string[], enabled: boolean) =>
    catalog.write(client => client.call('tools.set_enabled', { names, enabled }))
  const detail = shown.find(row => row.name === selected)
  return (
    <>
      <div className="cap-filters">
        <strong>
          {t.t('skills.toolsetsEnabled', {
            enabled: rows.filter(row => row.enabled).length,
            total: rows.length,
          })}
        </strong>
        <span>
          ·{' '}
          {t.t('catalog.toolsets.toolCount', {
            count: new Set(rows.filter(row => row.enabled).flatMap(row => row.tools)).size,
          })}
        </span>
      </div>
      <Controls selected={shown} disabled={catalog.disabled} sort={sort} setSort={setSort} change={change} />
      {shown.length === 0 && <p>{t.t('skills.noToolsetsTitle')}</p>}
      <div className="cap-grid">
        {shown.map(row => (
          <article key={row.name} className="cap-card" data-toolset={row.name}>
            <button className="cap-open" type="button" onClick={() => select(row.name)}>
              <span>{row.name}</span>
              <strong>{row.description}</strong>
              <span>{row.tools.join(' · ')}</span>
            </button>
            <div className="cap-actions">
              <small>{t.t('catalog.toolsets.toolCount', { count: row.tools.length })}</small>
              {row.usage !== null && row.usage > 0 && (
                <span className="ms-auto text-xs">{t.t('skills.usageCount', { count: row.usage })}</span>
              )}
              <Switch
                size="xs"
                aria-label={row.name}
                checked={row.enabled}
                disabled={catalog.disabled}
                onCheckedChange={enabled => void change([row.name], enabled)}
              />
            </div>
          </article>
        ))}
      </div>
      {detail && (
        <Dialog
          open
          onOpenChange={open => {
            if (!open) select(null)
          }}
        >
          <DialogContent closeLabel={t.t('common.close')}>
            <DialogTitle>{detail.description}</DialogTitle>
            <DialogDescription>{t.t('skills.agentScopeHint')}</DialogDescription>
            <div className="cap-actions">
              <strong>{t.t('catalog.toolsets.toolCount', { count: detail.tools.length })}</strong>
              <Switch
                checked={detail.enabled}
                disabled={catalog.disabled}
                aria-label={detail.description}
                onCheckedChange={enabled => void change([detail.name], enabled)}
              />
            </div>
            {detail.name === 'terminal' && <TerminalBackendPanel key={profile} profile={profile} />}
            {detail.tools.map(tool => (
              <div key={tool} className="cap-actions text-xs select-text">
                <code>{tool}</code>
                {counts && <small>{t.t('skills.usageCount', { count: counts.get(tool) ?? 0 })}</small>}
              </div>
            ))}
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}
