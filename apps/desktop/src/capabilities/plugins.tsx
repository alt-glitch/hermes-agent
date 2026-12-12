/** Inspection reads the manifest without activating code. An install or enable
 * always carries the exact revision that the user reviewed. */
import type { PluginInfo, PluginOffer, WireClient } from '@hermes/wire'
import { useCallback, useState } from 'react'

import { useInstallLink } from '../app/deep-link-relay'
import type { PluginDraft } from '../app/deep-links'
import { DesktopInventory } from '../plugins/inventory'
import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '../ui/dialog'
import { Codicon } from '../ui/icon'
import { Input } from '../ui/input'
import { Switch } from '../ui/switch'
import { useInventory, type Inventory } from './inventory'
import { PluginCatalog, PluginSource } from './plugin-catalog'
import { PluginOptions, type Options } from './plugin-options'

type Panel =
  | { kind: 'install'; browse?: boolean; draft?: PluginDraft }
  | { kind: 'enable' | 'remove' | 'options' | 'about'; plugin: PluginInfo }

interface Props {
  readonly profile: string
  readonly catalog: Inventory<readonly PluginInfo[]>
  readonly needle: string
  readonly changed: () => void
}

export const Plugins = ({ profile, catalog, needle, changed }: Props) => {
  const { t } = useServices()
  const link = useInstallLink(profile, 'plugins')
  const [panel, show] = useState<Panel | null>(
    link?.tab === 'plugins' ? { kind: 'install', draft: link.plugin } : null,
  )
  const rows = catalog.value
  if (rows === null) return null
  const shown = rows.filter(row =>
    [row.id, row.name, row.description, ...row.tools].some(term => term.toLowerCase().includes(needle)),
  )
  const write = async (operation: (client: WireClient) => Promise<unknown>) => {
    if (await catalog.write(operation)) {
      show(null)
      changed()
    }
  }
  return (
    <>
      <div className="cap-filters">
        <span className="me-auto">{t.t('skills.plugins.agentBlurb')}</span>
        <Button
          variant="outline"
          disabled={catalog.disabled}
          onClick={() => show({ kind: 'install', browse: true })}
        >
          <Codicon name="search" />
          {t.t('catalog.explorePlugins')}
        </Button>
        <Button disabled={catalog.disabled} onClick={() => show({ kind: 'install' })}>
          <Codicon name="add" />
          {t.t('settings.plugins.installModal.title')}
        </Button>
      </div>
      <DesktopInventory needle={needle} />
      {!shown.length && <p>{t.t(rows.length ? 'catalog.noResults' : 'skills.plugins.empty')}</p>}
      <div className="cap-grid">
        {shown.map(plugin => (
          <article key={plugin.id} className="cap-card" data-plugin={plugin.id}>
            <button type="button" className="cap-open" onClick={() => show({ kind: 'about', plugin })}>
              <span>
                {plugin.id} {plugin.version}
              </span>
              <strong>{plugin.name}</strong>
              <span>{plugin.description}</span>
              {plugin.problems.length > 0 && (
                <span className="text-destructive">{plugin.problems.join(' · ')}</span>
              )}
            </button>
            <div className="cap-actions">
              <small>{plugin.state}</small>
              <Switch
                aria-label={plugin.name}
                size="xs"
                checked={plugin.enabled}
                disabled={catalog.disabled || (!plugin.enabled && !plugin.compatible)}
                onCheckedChange={enabled => {
                  if (enabled) show({ kind: 'enable', plugin })
                  else
                    void write(client =>
                      client.call('plugins.enable', {
                        plugin: plugin.id,
                        revision: plugin.revision,
                        enabled,
                      }),
                    )
                }}
              />
            </div>
          </article>
        ))}
      </div>
      {panel && (
        <Dialog
          open
          onOpenChange={open => {
            if (!open) show(null)
          }}
        >
          <DialogContent closeLabel={t.t('common.close')} className="max-w-[min(92vw,36rem)]">
            {panel.kind === 'install' ? (
              <InstallRequest
                profile={profile}
                draft={panel.draft}
                disabled={catalog.disabled}
                write={write}
                browse={!!panel.browse}
                installed={rows}
              />
            ) : (
              <PluginDetail
                key={panel.kind}
                panel={panel}
                profile={profile}
                disabled={catalog.disabled}
                write={write}
                show={show}
              />
            )}
            {catalog.error && (
              <p role="alert" className="cap-error">
                {catalog.error}
              </p>
            )}
          </DialogContent>
        </Dialog>
      )}
    </>
  )
}

interface ActionProps {
  readonly profile: string
  readonly disabled: boolean
  readonly write: (operation: (client: WireClient) => Promise<unknown>) => Promise<void>
}

const Review = ({ info }: { readonly info: PluginInfo }) => {
  const { t } = useServices()
  const secrets = info.settings.filter(field => field.type === 'secret').map(field => field.env)
  return (
    <div className="grid gap-2 text-xs select-text wrap-anywhere">
      <strong>
        {info.name} · {info.id} {info.version}
      </strong>
      {info.description}
      <div>{info.source}</div>
      <code>{info.revision}</code>
      {info.capabilities.length > 0 && (
        <div>
          {t.t('skills.plugins.capabilitiesTitle')} · {info.capabilities.join(', ')}
        </div>
      )}
      {info.tools.length > 0 && (
        <div>
          {t.t('catalog.tools')} · {info.tools.join(', ')}
        </div>
      )}
      {secrets.length > 0 && (
        <div>
          {t.t('profiles.env')} · {secrets.join(', ')}
        </div>
      )}
      {info.problems.length > 0 && (
        <p role="alert" className="cap-error">
          {info.problems.join(' · ')}
        </p>
      )}
    </div>
  )
}

interface InstallProps extends ActionProps {
  readonly browse: boolean
  readonly installed: readonly PluginInfo[]
  readonly draft: PluginDraft | undefined
}

const InstallRequest = (props: InstallProps) =>
  props.draft && 'catalog' in props.draft ? (
    <LinkedCatalog {...props} id={props.draft.catalog} />
  ) : (
    <Install {...props} />
  )

const LinkedCatalog = ({ id, ...props }: InstallProps & { readonly id: string }) => {
  const { t } = useServices()
  const load = useCallback((client: WireClient) => client.call('plugins.search', { query: id }), [id])
  const { value, error, refresh } = useInventory(props.profile, load)
  const offer = value?.plugins.find(plugin => plugin.id === id)
  const installed = props.installed.some(plugin => plugin.id === id)
  if (offer && !installed) return <Install {...props} initial={offer} />
  return (
    <>
      <DialogTitle>{id}</DialogTitle>
      <DialogDescription>
        {installed
          ? t.t('catalog.installed')
          : error
            ? t.t('skills.plugins.deepLinkCatalogUnavailable')
            : value
              ? t.t('skills.plugins.deepLinkCatalogUnknown', { name: id })
              : t.t('skills.loading')}
      </DialogDescription>
      {error && <Button onClick={() => void refresh()}>{t.t('common.retry')}</Button>}
    </>
  )
}

const Install = ({
  profile,
  disabled,
  write,
  browse,
  installed,
  initial,
  draft,
}: InstallProps & { initial?: PluginOffer }) => {
  const { backends, t } = useServices()
  const [source, setSource] = useState(draft && 'repo' in draft ? draft.repo : '')
  const [ref, setRef] = useState(draft && 'repo' in draft ? draft.ref : '')
  const [offer, select] = useState<PluginOffer | null>(initial ?? null)
  const target = offer
    ? { source: 'catalog:' + offer.id, ref: offer.ref }
    : { source: source.trim(), ref: ref.trim() }
  const [review, setReview] = useState<PluginInfo | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const inspect = async () => {
    setPending(true)
    setError(null)
    try {
      const client = await backends.client(profile)
      const info = await client.call('plugins.inspect', target)
      if (offer && offer.id !== info.id)
        throw new Error('This source declares a different plugin ID. Review the repository directly.')
      setReview(info)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setPending(false)
    }
  }
  return (
    <>
      <DialogTitle>
        {t.t(browse && !offer ? 'catalog.explorePlugins' : 'settings.plugins.installModal.title')}
      </DialogTitle>
      <DialogDescription>
        {t.t('settings.plugins.installModal.agentTargetRemote', { profile })} · {backends.connection}
      </DialogDescription>
      {browse && (
        <div hidden={!!offer}>
          <PluginCatalog profile={profile} installed={installed} select={select} />
        </div>
      )}
      {error !== null && (
        <p className="cap-error" role="alert">
          {error}
        </p>
      )}
      {!review && offer && (
        <>
          <PluginSource offer={offer} />
          <DialogFooter>
            {browse && (
              <Button
                variant="outline"
                disabled={pending}
                onClick={() => {
                  select(null)
                  setError(null)
                }}
              >
                {t.t('catalog.back')}
              </Button>
            )}
            <Button disabled={pending} loading={pending} onClick={() => void inspect()}>
              {t.t('settings.plugins.installModal.reviewRepository')}
            </Button>
          </DialogFooter>
        </>
      )}
      {!review && !offer && !browse && (
        <form
          className="grid gap-3 text-xs"
          onSubmit={event => {
            event.preventDefault()
            void inspect()
          }}
        >
          <label className="grid gap-1">
            {t.t('catalog.source')}
            <Input
              name="source"
              required
              disabled={pending}
              value={source}
              onChange={event => setSource(event.currentTarget.value)}
              placeholder="hermes-tern, owner/repo, https://… or /path/to/plugin"
            />
          </label>
          <label className="grid gap-1">
            {t.t('settings.plugins.installModal.pinToCommit')}
            <Input
              name="ref"
              disabled={pending}
              pattern="[a-fA-F0-9]{40}"
              value={ref}
              onChange={event => setRef(event.currentTarget.value)}
              placeholder={t.t('settings.plugins.installModal.pinToCommitPlaceholder')}
            />
          </label>
          <Button loading={pending} type="submit" disabled={pending || !source.trim()}>
            {t.t('settings.plugins.installModal.reviewRepository')}
          </Button>
        </form>
      )}
      {review && (
        <>
          <Review info={review} />
          <p className="text-xs">{t.t('settings.plugins.installModal.securityIntro')}</p>
          <label className="flex items-center gap-2 text-xs">
            <Switch
              checked={enabled}
              disabled={disabled || !review.compatible}
              onCheckedChange={setEnabled}
            />
            {t.t('settings.plugins.installModal.enableAgent')}
          </label>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => {
                setEnabled(false)
                setReview(null)
              }}
            >
              {t.t('common.back')}
            </Button>
            <Button
              disabled={disabled}
              onClick={() =>
                void write(client =>
                  client.call('plugins.install', {
                    ...target,
                    revision: review.revision,
                    enabled,
                  }),
                )
              }
            >
              {t.t('settings.plugins.installModal.install')}
            </Button>
          </DialogFooter>
        </>
      )}
    </>
  )
}

interface DetailProps extends ActionProps {
  readonly panel: Exclude<Panel, { kind: 'install' }>
  readonly show: (panel: Panel | null) => void
}

const PluginDetail = ({ profile, disabled, panel, show, write }: DetailProps) => {
  const { t } = useServices()
  const { kind, plugin } = panel
  const target = { plugin: plugin.id, revision: plugin.revision }
  const save = ({ values, secrets }: Options) =>
    void write(async client => {
      if (Object.keys(values).length) await client.call('plugins.settings', { plugin: plugin.id, values })
      const replies = await Promise.allSettled(secrets.map(secret => client.call('secrets.set', secret)))
      const failed = secrets.filter((_, i) => replies[i]?.status === 'rejected')
      if (failed.length)
        throw new Error(
          `Could not save ${failed.map(item => item.name).join(', ')}. Other changes were saved.`,
        )
    })
  return (
    <>
      <DialogTitle className="me-8">
        {kind === 'remove' ? t.t('skills.plugins.uninstallConfirmTitle', { name: plugin.name }) : plugin.name}
      </DialogTitle>
      <DialogDescription>{t.t('skills.plugins.halfAgentIn', { profile })}</DialogDescription>
      {kind === 'options' ? (
        <PluginOptions plugin={plugin} disabled={disabled} save={save} />
      ) : (
        <>
          <Review info={plugin} />
          {kind === 'enable' && (
            <p className="text-xs">
              Enable only plugins you trust. Plugin code runs with your agent’s permissions.
            </p>
          )}
          {kind === 'remove' && (
            <p className="text-xs">
              {t.t('skills.plugins.uninstallConfirmBody', { name: plugin.name, profile })}
            </p>
          )}
          <DialogFooter>
            {kind === 'about' ? (
              <>
                <Button
                  variant="destructiveOutline"
                  disabled={disabled}
                  onClick={() => show({ kind: 'remove', plugin })}
                >
                  {t.t('skills.plugins.uninstall')}
                </Button>
                {plugin.settings.length > 0 && (
                  <Button disabled={disabled} onClick={() => show({ kind: 'options', plugin })}>
                    {t.t('skills.plugins.pluginOptions')}
                  </Button>
                )}
              </>
            ) : (
              <>
                <Button variant="outline" onClick={() => show(null)}>
                  {t.t('common.cancel')}
                </Button>
                {kind === 'enable' ? (
                  <Button
                    disabled={disabled}
                    onClick={() =>
                      void write(client => client.call('plugins.enable', { ...target, enabled: true }))
                    }
                  >
                    {t.t('common.confirm')}
                  </Button>
                ) : (
                  <Button
                    variant="destructive"
                    disabled={disabled}
                    onClick={() => void write(client => client.call('plugins.remove', target))}
                  >
                    {t.t('skills.plugins.uninstall')}
                  </Button>
                )}
              </>
            )}
          </DialogFooter>
        </>
      )}
    </>
  )
}
