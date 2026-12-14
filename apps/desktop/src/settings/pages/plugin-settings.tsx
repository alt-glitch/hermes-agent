/**
 * Settings > Plugins (main `app/settings/plugin-settings.tsx` PluginSettingsOverview): the options
 * installed plugins add, one row per plugin that declares settings, each opening its form; with none,
 * main's empty state and its way to the Hermes Market. The list is per agent (the "Applies to" scope
 * above it), so an agent without the plugin never strands the user.
 */

import type { PluginInfo, WireClient } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../../app/services'
import { useInventory } from '../../capabilities/inventory'
import { PluginOptions, type Options } from '../../capabilities/plugin-options'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../../ui/dialog'
import { EmptyState } from '../../ui/empty-state'
import { Codicon } from '../../ui/icon'

const plugins = async (client: WireClient) => (await client.call('plugins.list')).plugins

const MANAGE_PLUGINS_HREF = '#/capabilities?tab=plugins'

export const PluginSettings = ({ profile }: { readonly profile: string }) => {
  const { t } = useServices()
  const inventory = useInventory(profile, plugins)
  const [open, setOpen] = useState<PluginInfo | null>(null)
  const entries = (inventory.value ?? []).filter(plugin => plugin.settings.length > 0)
  const save = ({ values, secrets }: Options) => {
    const plugin = open
    if (plugin === null) return
    void inventory
      .write(async client => {
        if (Object.keys(values).length) await client.call('plugins.settings', { plugin: plugin.id, values })
        await Promise.all(secrets.map(secret => client.call('secrets.set', secret)))
      })
      .then(done => done && setOpen(null))
  }
  if (inventory.value === null) {
    return inventory.error === null ? null : (
      <p role="alert" className="s-hint">
        {inventory.error}
      </p>
    )
  }
  return (
    <>
      {entries.length === 0 ? (
        <EmptyState
          action={<a href={MANAGE_PLUGINS_HREF}>{t.t('settings.pluginPages.manage')}</a>}
          title={t.t('settings.pluginPages.empty')}
        />
      ) : (
        <div className="mt-2 grid overflow-hidden rounded-lg border border-(--ui-stroke-tertiary)">
          {entries.map(plugin => (
            <button
              className="flex min-h-11 items-center gap-3 border-b border-(--ui-stroke-tertiary) px-3 text-left transition-colors last:border-b-0 hover:bg-(--chrome-action-hover)"
              data-testid={`plugin-settings-row-${plugin.id}`}
              key={plugin.id}
              onClick={() => setOpen(plugin)}
              type="button"
            >
              <Codicon className="shrink-0 text-(--ui-text-tertiary)" name="extensions" />
              <span className="min-w-0 flex-1 truncate text-[length:var(--conversation-text-font-size)]">
                {plugin.name}
              </span>
              <Codicon className="text-(--ui-text-tertiary)" name="chevron-right" />
            </button>
          ))}
        </div>
      )}
      {open && (
        <Dialog open onOpenChange={next => !next && setOpen(null)}>
          <DialogContent closeLabel={t.t('common.close')} className="max-w-[min(92vw,36rem)]">
            <DialogTitle>{open.name}</DialogTitle>
            <DialogDescription>{t.t('skills.plugins.halfAgentIn', { profile })}</DialogDescription>
            <PluginOptions disabled={inventory.disabled} plugin={open} save={save} />
            {inventory.error && (
              <p role="alert" className="cap-error">
                {inventory.error}
              </p>
            )}
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}
