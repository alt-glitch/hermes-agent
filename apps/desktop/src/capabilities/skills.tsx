import type { Skill, WireClient } from '@hermes/wire'
import { useState } from 'react'

import { useInstallLink } from '../app/deep-link-relay'
import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { Switch } from '../ui/switch'
import { Controls, order } from './controls'
import { useInventory, type Inventory } from './inventory'

import { SkillDialog } from './skill-dialog'
import { SkillOfferDialog } from './skill-offer'
import { SkillUpdatesDialog } from './skill-updates'

const offers = async (client: WireClient) => (await client.call('skills.catalog')).skills

interface Props {
  readonly profile: string
  readonly catalog: Inventory<readonly Skill[]>
  readonly needle: string
}

export const Skills = ({ profile, catalog, needle }: Props) => {
  const { t, slashCommands } = useServices()
  const [selected, select] = useState<Skill | null>(null)
  const [category, setCategory] = useState('')
  const [source, setSource] = useState('')
  const [list, setList] = useState(false)
  const [sort, setSort] = useState('most')
  const [updates, setUpdates] = useState(false)
  const link = useInstallLink(profile, 'skills')
  const [linked, review] = useState(link?.tab === 'skills')
  const [identifier, preview] = useState<string | null>(link?.tab === 'skills' ? link.identifier : null)
  const optional = useInventory(profile, offers)
  const refresh = async () => {
    await Promise.all([catalog.refresh(), optional.refresh(), slashCommands(profile).load(profile)])
  }
  const rows = catalog.value
  if (rows === null) return null
  const labels = {
    bundled: t.t('skills.provenance.bundled'),
    user: t.t('skills.provenance.agent'),
    hub: t.t('skills.provenance.hub'),
    plugin: t.t('skills.tabPlugins'),
    external: 'External',
  }
  const available = (optional.value ?? []).filter(skill => !skill.installed)
  const categories = [
    ...new Set([...rows, ...available].map(skill => skill.category).filter(Boolean)),
  ].toSorted()
  const matches = available.filter(
    skill =>
      (!category || skill.category === category) &&
      (!source || source === 'official') &&
      [skill.name, skill.identifier, skill.description, skill.category].some(term =>
        term.toLowerCase().includes(needle),
      ),
  )
  const sources = [...new Set(rows.map(skill => skill.source))]
  const shown = rows
    .filter(
      skill =>
        (!category || skill.category === category) &&
        (!source || skill.source === source) &&
        [skill.name, skill.command ?? '', skill.description, skill.category].some(term =>
          term.toLowerCase().includes(needle),
        ),
    )
    .toSorted(order(sort))
  const change = (names: readonly string[], enabled: boolean) =>
    catalog.write(async client => {
      await client.call('skills.set_enabled', { names, enabled })
      await slashCommands(profile).load(profile)
    })
  return (
    <>
      <div className="cap-filters">
        <select
          aria-label={t.t('catalog.category')}
          value={category}
          onChange={event => setCategory(event.currentTarget.value)}
        >
          <option value="">{t.t('catalog.allCategories')}</option>
          {categories.map(name => (
            <option key={name}>{name}</option>
          ))}
        </select>
        <select
          aria-label={t.t('catalog.source')}
          value={source}
          onChange={event => setSource(event.currentTarget.value)}
        >
          <option value="">{t.t('catalog.allSources')}</option>
          <option value="official">{t.t('skills.officialPill')}</option>
          {sources.map(key => (
            <option key={key} value={key}>
              {labels[key]}
            </option>
          ))}
        </select>
        <span className="ms-auto">{t.t('catalog.results', { count: shown.length + matches.length })}</span>
        {rows.some(row => row.source === 'hub') && (
          <Button variant="outline" onClick={() => setUpdates(true)}>
            <Codicon name="cloud-download" /> {t.t('skills.plugins.checkForUpdates')}
          </Button>
        )}
        <Button variant="outline" onClick={() => preview('')}>
          <Codicon name="add" /> {t.t('skills.hub.install')}
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={t.t(list ? 'catalog.cardView' : 'catalog.listView')}
          onClick={() => setList(!list)}
        >
          <Codicon name={list ? 'layout' : 'list-flat'} />
        </Button>
      </div>
      {shown.length > 0 && (
        <Controls
          selected={shown.filter(skill => !skill.essential)}
          disabled={catalog.disabled}
          sort={sort}
          setSort={setSort}
          change={change}
        />
      )}
      {optional.error && (
        <p className="cap-error" role="alert">
          {optional.error}{' '}
          <Button variant="textStrong" onClick={() => void optional.refresh()}>
            {t.t('common.retry')}
          </Button>
        </p>
      )}
      {updates && <SkillUpdatesDialog profile={profile} close={() => setUpdates(false)} refresh={refresh} />}
      {identifier !== null && (
        <SkillOfferDialog
          profile={profile}
          identifier={identifier}
          fromLink={linked}
          close={() => {
            review(false)
            preview(null)
          }}
          refresh={refresh}
        />
      )}
      {shown.length === 0 && matches.length === 0 && optional.value !== null && (
        <p>
          {t.t('skills.noSkillsTitle')} {t.t('skills.noSkillsDesc')}
        </p>
      )}
      {selected && (
        <SkillDialog
          profile={profile}
          skill={rows.find(row => row.name === selected.name) ?? selected}
          close={() => select(null)}
          refresh={refresh}
        />
      )}
      <div className="cap-grid" data-list={list}>
        {shown.map(skill => (
          <article key={skill.name} className="cap-card" data-skill={skill.name}>
            <button className="cap-open" type="button" onClick={() => select(skill)}>
              <span>{skill.category}</span>
              <strong>
                {skill.name} {skill.locked && <Codicon name="lock" />}
              </strong>
              <span>{skill.description || t.t('skills.noDescription')}</span>
            </button>
            <div className="cap-actions">
              <small>{labels[skill.source]}</small>
              {skill.usage !== null && skill.usage > 0 && (
                <span className="ms-auto text-xs">{t.t('skills.usageCount', { count: skill.usage })}</span>
              )}
              <Switch
                size="xs"
                aria-label={skill.name}
                disabled={catalog.disabled || skill.essential}
                checked={skill.enabled}
                onCheckedChange={enabled => void change([skill.name], enabled)}
              />
            </div>
          </article>
        ))}
      </div>
      {matches.length > 0 && (
        <>
          <h2 className="mt-7 mb-3 font-semibold">
            {t.t('skills.officialCatalog')} · {matches.length}
          </h2>
          <div className="cap-grid" data-list={list}>
            {matches.map(offer => (
              <article key={offer.identifier} className="cap-card" data-offer={offer.identifier}>
                <button className="cap-open" type="button" onClick={() => preview(offer.identifier)}>
                  <span>{offer.category}</span>
                  <strong>{offer.name}</strong>
                  <span>{offer.description}</span>
                </button>
                <div className="cap-actions">
                  <small>{offer.upstream || t.t('skills.officialPill')}</small>
                  <Button variant="outline" size="xs" onClick={() => preview(offer.identifier)}>
                    {t.t('skills.hub.preview')}
                  </Button>
                </div>
              </article>
            ))}
          </div>
        </>
      )}
    </>
  )
}
