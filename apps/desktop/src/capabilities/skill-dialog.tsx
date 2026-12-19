import type { Skill, SkillDocument } from '@hermes/wire'
import { lazy, Suspense, useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { Markdown } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { Codicon } from '../ui/icon'

const CodeEditor = lazy(async () => ({ default: (await import('../ui/code-editor')).CodeEditor }))

interface Props {
  readonly profile: string
  readonly skill: Skill
  readonly close: () => void
  readonly refresh: () => Promise<void>
}

export const SkillDialog = ({ profile, skill, close, refresh }: Props) => {
  const { t, backends, skillDraft } = useServices()
  const { newChat } = useCommands()
  const read = useMemo(
    () => createResource(async name => (await backends.client(profile)).call('skills.view', { name })),
    [backends, profile],
  )
  const state = useStore(read.state)
  const [draft, edit] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const { command, name } = skill
  const doc = state.value
  const dirty = draft !== null && draft !== doc?.content

  useEffect(() => {
    void read.load(name)
  }, [name, read])

  const change = async (before: SkillDocument) => {
    if (busy) return
    setBusy(true)
    setFailure(null)
    try {
      const client = await backends.client(profile)
      if (draft === null) {
        read.push(name, await client.call('skills.lock', { name, locked: !before.locked }))
        await refresh()
      } else {
        const updated = await client.call('skills.edit', { name, content: draft, revision: before.revision })
        read.push(name, updated)
        edit(null)
        await refresh()
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally {
      setBusy(false)
    }
  }

  const uninstall = async (revision: string) => {
    if (busy) return
    setBusy(true)
    setFailure(null)
    try {
      const client = await backends.client(profile)
      await client.call('skills.uninstall', { name, revision })
      await refresh()
      close()
    } catch (error) {
      setRemoving(false)
      setFailure(error instanceof Error ? error.message : String(error))
    } finally {
      setBusy(false)
    }
  }

  const discard = () => {
    edit(null)
    setFailure(null)
    void read.load(name)
  }
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open && !dirty && !busy) close()
      }}
    >
      <DialogContent
        className="max-w-[min(92vw,46rem)]"
        closeLabel={dirty || busy ? null : t.t('common.close')}
      >
        <DialogTitle className="me-8 break-words">{name}</DialogTitle>
        <DialogDescription>{skill.description}</DialogDescription>
        {skill.usage !== null && skill.usage > 0 && (
          <p className="text-xs text-(--ui-text-tertiary)" data-skill-usage>
            {t.t('skills.usageCount', { count: skill.usage })}
          </p>
        )}
        {state.status === 'failed' ? (
          <div role="alert">
            {state.error instanceof Error ? state.error.message : t.t('skills.hub.previewFailed')}
            <Button onClick={() => void read.load(name)}>{t.t('common.retry')}</Button>
          </div>
        ) : doc === null ? (
          <p>{t.t('common.loading')}</p>
        ) : (
          <>
            {failure !== null && (
              <p className="cap-error" role="alert">
                {failure}
              </p>
            )}
            {removing ? (
              <>
                <p>
                  Uninstall {name} from {profile}? A copy of the skill and your edits will stay under
                  skills/.hub/removed.
                </p>
                <div className="flex justify-end gap-2">
                  <Button disabled={busy} variant="outline" onClick={() => setRemoving(false)}>
                    {t.t('common.cancel')}
                  </Button>
                  <Button disabled={busy} variant="destructive" onClick={() => void uninstall(doc.revision)}>
                    {t.t('common.confirm')}
                  </Button>
                </div>
              </>
            ) : draft !== null ? (
              <>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {dirty && <span className="me-auto text-xs">{t.t('profiles.unsavedChanges')}</span>}
                  <Button disabled={busy} onClick={discard} variant="outline">
                    {dirty ? t.t('features.agentOverview.discardChanges') : t.t('common.cancel')}
                  </Button>
                  <Button disabled={!dirty || busy} onClick={() => void change(doc)}>
                    {t.t('common.save')}
                  </Button>
                </div>
                <div className="flex h-[48vh] min-h-0">
                  <Suspense fallback={t.t('preview.loading')}>
                    <CodeEditor
                      filename="SKILL.md"
                      initial={doc.content}
                      readOnly={busy}
                      onChange={edit}
                      onSave={() => {
                        if (dirty) void change(doc)
                      }}
                    />
                  </Suspense>
                </div>
              </>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  {skill.source !== 'plugin' && (
                    <>
                      <Button disabled={busy} onClick={() => edit(doc.content)} variant="outline">
                        <Codicon name="edit" />
                        {t.t('skills.edit')}
                      </Button>
                      <Button
                        aria-pressed={doc.locked}
                        disabled={busy}
                        variant="outline"
                        onClick={() => void change(doc)}
                        title={t.t(doc.locked ? 'skills.lockHint' : 'skills.unlockedHint')}
                      >
                        <Codicon name={doc.locked ? 'lock' : 'unlock'} />
                        {t.t(doc.locked ? 'skills.locked' : 'skills.lock')}
                      </Button>
                    </>
                  )}
                  {skill.source === 'hub' && (
                    <Button disabled={busy} variant="destructiveOutline" onClick={() => setRemoving(true)}>
                      {t.t('skills.hub.uninstall')}
                    </Button>
                  )}
                  {command !== null && (
                    <Button
                      disabled={busy}
                      className="ms-auto"
                      onClick={() => {
                        skillDraft.set({ profile, command })
                        newChat(profile)
                      }}
                    >
                      <Codicon name="comment-discussion" />
                      {t.t('commandCenter.nav.newChat.title')} · {command}
                    </Button>
                  )}
                </div>
                <div className="cap-doc">
                  <Markdown live={false} text={doc.content} />
                </div>
                <p className="text-xs text-(--ui-text-tertiary)">{t.t('skills.changesApplyNewSessions')}</p>
              </>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
