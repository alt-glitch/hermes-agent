/**
 * Hugging Face behind the curated catalog: search, a repository's builds with a fit for this machine,
 * download one, or add a GGUF already on this machine (main's `local-models-browse.tsx`).
 */

import type { LocalFileGroup, LocalHubHit, LocalJob } from '@hermes/wire'
import { IconCpu, IconDownload, IconFolderOpen, IconLoader2 } from '@tabler/icons-react'
import { useEffect, useRef, useState } from 'react'

import { Button } from '../../ui/button'
import { cn } from '../../ui/cn'
import { SearchBox } from '../row'
import { failed, runningDownloadFor, useLocalModelsScope } from './context'
import { downloadStatusText, gbLabel, LocalModelDownloadActions, percentOf } from './download-progress'
import { ListRow, Pill, ProgressBar, SectionFrame, type PillTone } from './frame'

const FIT_TONE: Readonly<Record<LocalFileGroup['fit'], PillTone>> = {
  'fits-gpu': 'success',
  'needs-ram': 'warn',
  'too-big': 'destructive',
  unknown: 'muted',
}

/** The backend's derivation: the first file's name, split suffix stripped (the id its job carries). */
const browsedModelId = (group: LocalFileGroup): string => {
  const first = group.paths[0] ?? ''
  const name = first.split('/').pop() ?? first
  return name.replace(/-\d{5}-of-\d{5}\.gguf$/i, '').replace(/\.gguf$/i, '')
}

const SEARCH_DEBOUNCE_MS = 350

export const LocalModelsBrowseSection = ({ jobs }: { readonly jobs: readonly LocalJob[] }) => {
  const scope = useLocalModelsScope()
  const { models, t, toasts } = scope
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<readonly LocalHubHit[]>([])
  const [searching, setSearching] = useState(false)
  const [openRepo, setOpenRepo] = useState<string | null>(null)
  const [files, setFiles] = useState<readonly LocalFileGroup[]>([])
  const [listing, setListing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // A stale search answer must never overwrite a newer query's hits.
  const searchSeq = useRef(0)

  useEffect(() => {
    const q = query.trim()
    const seq = ++searchSeq.current
    if (q.length < 2) {
      setHits([])
      setSearching(false)
      return
    }
    setSearching(true)
    const handle = setTimeout(() => {
      void models
        .client()
        .then(client => client.call('local_models.search', { q, limit: 20 }))
        .then(
          result => {
            if (searchSeq.current === seq) {
              setHits(result.hits)
              setError(null)
            }
            return undefined
          },
          (cause: unknown) => {
            if (searchSeq.current === seq) setError(cause instanceof Error ? cause.message : String(cause))
          },
        )
        .finally(() => {
          if (searchSeq.current === seq) setSearching(false)
        })
    }, SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(handle)
  }, [query, models])

  const openFiles = (repo: string): void => {
    setOpenRepo(repo)
    setFiles([])
    setListing(true)
    void models
      .client()
      .then(client => client.call('local_models.search_files', { repo }))
      .then(
        result => setFiles(result.files),
        (cause: unknown) => setError(cause instanceof Error ? cause.message : String(cause)),
      )
      .finally(() => setListing(false))
  }

  const startBrowsedDownload = async (repo: string, group: LocalFileGroup): Promise<void> => {
    try {
      const client = await models.client()
      const started = await client.call('local_models.download_browsed', { repo, paths: group.paths })
      const title = t.t('settings.localModels.title')
      if (started.already_downloaded) {
        toasts.show({ kind: 'info', title, message: t.t('settings.localModels.browseAlreadyDownloaded') })
        return
      }
      models.watch(started.job_id)
      toasts.show({
        kind: 'info',
        title,
        message: t.t('settings.localModels.browseDownloadStarted', { name: started.model_id }),
      })
      models.refresh()
    } catch (cause) {
      failed(scope, t.t('settings.localModels.browseTitle'), cause)
    }
  }

  const sideload = async (): Promise<void> => {
    try {
      const path = await scope.pickGguf()
      if (path === null) return
      const client = await models.client()
      const added = await client.call('local_models.sideload', { path })
      toasts.show({
        kind: 'success',
        title: t.t('settings.localModels.title'),
        message: added.already_present
          ? t.t('settings.localModels.sideloadAlreadyPresent')
          : t.t('settings.localModels.sideloadDone', { name: added.model_id }),
      })
      models.refresh()
    } catch (cause) {
      failed(scope, t.t('settings.localModels.browseTitle'), cause)
    }
  }

  return (
    <SectionFrame
      aside={
        <Button onClick={() => void sideload()} size="sm" variant="outline">
          <IconFolderOpen className="mr-1 size-3.5" />
          {t.t('settings.localModels.sideloadButton')}
        </Button>
      }
      title={t.t('settings.localModels.browseTitle')}
    >
      <div className="global-settings-card-body" id="local-model-browse">
        <p className="text-[0.75rem] text-muted-foreground">{t.t('settings.localModels.browseHint')}</p>
        <SearchBox
          onChange={setQuery}
          placeholder={t.t('settings.localModels.browsePlaceholder')}
          value={query}
        />
        {searching && (
          <p className="flex items-center gap-2 text-[0.75rem] text-muted-foreground">
            <IconLoader2 className="size-3 animate-spin" />
            {t.t('settings.localModels.browseSearching')}
          </p>
        )}
        {error && <p className="text-[0.75rem] text-destructive">{error}</p>}
        <div className="grid gap-1">
          {hits.map(hit => (
            <div data-repo={hit.repo} key={hit.repo}>
              <ListRow
                action={
                  <Button onClick={() => openFiles(hit.repo)} size="sm" variant="ghost">
                    {t.t(
                      openRepo === hit.repo
                        ? 'settings.localModels.browseRefresh'
                        : 'settings.localModels.browseShowFiles',
                    )}
                  </Button>
                }
                description={
                  <span>
                    {Intl.NumberFormat().format(hit.downloads)} {t.t('settings.localModels.browseDownloads')}
                    {' · '}
                    {Intl.NumberFormat().format(hit.likes)} {t.t('settings.localModels.browseLikes')}
                    {hit.gated ? ` · ${t.t('settings.localModels.browseGated')}` : ''}
                  </span>
                }
                title={<span className="font-mono text-[0.8rem]">{hit.repo}</span>}
              />
              {openRepo === hit.repo && (
                <div className="ml-4 grid grid-cols-[repeat(auto-fill,minmax(11rem,1fr))] gap-1.5 border-l border-(--ui-border) py-1 pl-3">
                  {listing && (
                    <p className="col-span-full flex items-center gap-2 py-1 text-[0.75rem] text-muted-foreground">
                      <IconLoader2 className="size-3 animate-spin" />
                      {t.t('settings.localModels.browseListing')}
                    </p>
                  )}
                  {!listing && files.length === 0 && (
                    <p className="col-span-full py-1 text-[0.75rem] text-muted-foreground">
                      {t.t('settings.localModels.browseNoGguf')}
                    </p>
                  )}
                  {files.map(group => {
                    const dJob = runningDownloadFor(jobs, browsedModelId(group))
                    return (
                      <div
                        className={cn(
                          'flex flex-col gap-1 rounded-md border border-(--ui-border) px-2.5 py-1.5',
                          group.fit === 'too-big' && 'opacity-45',
                        )}
                        data-file-group={group.label}
                        key={group.label}
                      >
                        <span className="flex w-full items-center justify-between gap-2">
                          <span className="truncate font-mono text-[0.75rem]">
                            {group.label}
                            {group.paths.length > 1 ? ` ×${group.paths.length}` : ''}
                          </span>
                          <Button
                            aria-label={t.t('settings.localModels.browseDownloadAria', { name: group.label })}
                            className="h-6 shrink-0 px-2"
                            disabled={group.fit === 'too-big' || dJob !== null}
                            onClick={() => void startBrowsedDownload(hit.repo, group)}
                            size="sm"
                            variant="ghost"
                          >
                            {dJob ? (
                              <IconLoader2 className="size-3.5 animate-spin" />
                            ) : (
                              <IconDownload className="size-3.5" />
                            )}
                          </Button>
                        </span>
                        {dJob ? (
                          <>
                            <ProgressBar paused={dJob.status === 'paused'} percent={percentOf(dJob)} />
                            <span className="text-[0.68rem] text-muted-foreground">
                              {downloadStatusText(dJob, t)}
                            </span>
                            <LocalModelDownloadActions job={dJob} />
                          </>
                        ) : (
                          <span className="flex items-center justify-between gap-2">
                            <Pill tone={FIT_TONE[group.fit]}>
                              <IconCpu className="mr-1 size-3" />
                              {group.fit === 'fits-gpu'
                                ? t.t('settings.localModels.pillFitsGpu')
                                : group.fit === 'needs-ram'
                                  ? t.t('settings.localModels.pillUsesRam')
                                  : group.fit === 'too-big'
                                    ? t.t('settings.localModels.pillTooBig')
                                    : t.t('settings.localModels.browseFitUnknown')}
                            </Pill>
                            <span className="shrink-0 text-[0.7rem] text-muted-foreground">
                              {gbLabel(group.total_bytes)}
                            </span>
                          </span>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </SectionFrame>
  )
}
