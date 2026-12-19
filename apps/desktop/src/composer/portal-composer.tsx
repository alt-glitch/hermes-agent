/**
 * The portal shell's composer bar: add files, the message box with its rotating placeholder,
 * the model and effort pills, dictation and voice. The draft is a `DraftSlot` (drafts.ts).
 */

import { IconChevronDown, IconMicrophone, IconSquareFilled } from '@tabler/icons-react'
import { AudioLines, Layers3 } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import { useVoiceControls, VoiceStrip, VoiceOptionsMenu } from '../voice/controls'
import { useChatTab } from '../app/chat-profile'
import { useStore } from '../core/react'
import { useServices } from '../app/services'
import { effortShort, modelParts, providerName } from '../model/labels'
import { useAgentName } from '../profiles/agent-name'
import { EffortMenu, ModelMenu, useModelPicker } from '../menus/model-menu'
import { Codicon } from '../ui/icon'
import { Button } from '../ui/button'
import type { ComposerProps } from '../conversation/chat-view'
import { AttachMenu, AttachmentStrip, dropHandlers, useAttachments } from './attachments'
import { DictationStrip, useDictation } from './dictation'
import type { RestoredDraftNotice } from './gone'
import { QueuePanel } from './queue-panel'
import { TeammateWaits } from '../bots/teammate-waits'
import { ComposerEditor } from './editor'
import { CompletionList, useComposer } from './use-composer'
import { PortalPlaceholder, useCyclingPlaceholder } from './placeholder'
import { useComposerGrown } from './use-grown'
import './portal-composer.css'

/**
 * The composer's live region. It announces "Hermes is working" when a turn starts and, like
 * main's, keeps the words after the turn ends (a live region is not cleared on idle).
 */
/** main `composer/control-classes.ts` and `model-pill.tsx`. */
const GHOST_ICON_BTN =
  'size-(--composer-control-size) shrink-0 rounded-md text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground'
const PRIMARY_ICON_BTN =
  'size-(--composer-control-primary-size,var(--composer-control-size)) shrink-0 rounded-full p-0 bg-foreground text-background hover:bg-foreground/90 disabled:bg-foreground/30 disabled:text-background disabled:opacity-100'
const PILL =
  'h-(--composer-control-size) min-w-0 shrink gap-1 rounded-md px-2 text-xs font-normal text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-foreground'
/** main `components/chat/composer-dock.ts` composerSurfaceRing. */
const SURFACE_RING =
  'border border-[color-mix(in_srgb,var(--dt-composer-ring)_calc(18%*var(--composer-ring-strength)),var(--dt-input))]'
/** main ChatBar's rich input classes. */
const EDITOR =
  'w-full min-h-[1.625rem] min-h-(--composer-input-min-height) max-h-(--composer-input-max-height) cursor-text overflow-y-auto whitespace-pre-wrap break-words [overflow-wrap:anywhere] bg-transparent pb-1 pr-1 pt-1 leading-normal text-foreground outline-none'

const WorkingStatus = ({ busy }: { readonly busy: boolean }) => {
  const { t } = useServices()
  const [said, setSaid] = useState(false)
  useEffect(() => {
    if (busy) setSaid(true)
  }, [busy])
  return (
    <span aria-live="polite" className="sr-only" role="status">
      {busy || said ? t.t('composer.hermesWorking') : ''}
    </span>
  )
}

const RestoredDraft = ({
  notice,
  clear,
}: {
  readonly notice: RestoredDraftNotice
  readonly clear: () => void
}) => {
  const { t, toasts } = useServices()
  if (!useStore(notice.visible)) return null
  return (
    <div className="composer-status" data-slot="composer-restored-draft" role="status">
      <div className="composer-queue-row">
        <span className="composer-queue-text">{t.t('composer.restoredDraftNotice')}</span>
        <Button
          variant="ghost"
          size="xs"
          onClick={() => {
            try {
              if (notice.undo()) clear()
            } catch (error) {
              toasts.show({
                kind: 'error',
                message: error instanceof Error ? error.message : t.t('common.error'),
              })
            }
          }}
        >
          {t.t('composer.restoredDraftUndo')}
        </Button>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label={t.t('common.close')}
          onClick={() => notice.visible.set(false)}
        >
          <Codicon name="close" />
        </Button>
      </div>
    </div>
  )
}
export const PortalComposer = (props: ComposerProps) => {
  const { busy, onStop, live } = props
  const { t, workspace } = useServices()
  const tab = useChatTab()
  const { models } = tab
  const restored = live === null ? workspace.tabs.restored.get(tab) : null
  const active = useStore(workspace.tabs.active, current => current.key === tab.key)
  const picker = useModelPicker(props.profile, live)
  const { current, effort } = picker
  const attachments = useAttachments()
  const blocked = attachments.pending.length > 0 || attachments.unsaved !== null
  const composer = useComposer(props, attachments)
  const { editor, text, route, submit, setText } = composer
  const agent = useAgentName(props.profile)
  const model = current === null ? null : modelParts(current.model)
  const dictation = useDictation(composer.dictate)
  const voice = useVoiceControls(props, dictation)
  const field = useRef<HTMLDivElement>(null)
  const chips = attachments.list.length + attachments.pending.length
  const grown = useComposerGrown(field, chips)
  const [touched, setTouched] = useState(false)
  const empty = text === ''
  const dictating = dictation.status !== 'idle'
  const headline = useCyclingPlaceholder(agent, tab.key, touched || !empty || chips > 0 || dictating || busy)
  // The tool lane stands down while dictating (the strip owns stop and cancel), so its mic only starts.
  const micLabel = t.t('composer.dictate')
  const touch = () => setTouched(true)

  // main's ChatBar card: the dock, the composer root (a form), the shell, the surface with its
  // spectrum edge and backing, the fade layer, then the Portal body (`portal-composer.tsx`).
  const card = (body: ReactNode) => (
    <div className="portal-composer flex flex-col" data-redesigned-composer="" data-slot="composer-dock">
      {restored && <RestoredDraft notice={restored} clear={() => setText('')} />}
      {live !== null && <TeammateWaits profile={props.profile} session={live.id} />}
      {live !== null && <QueuePanel busy={busy} live={live} onEdit={setText} />}
      <form
        className="group/composer relative w-full overflow-visible rounded-2xl"
        data-portal-composer=""
        data-slot="composer-root"
        data-tip-region=""
        data-tour={active ? 'composer' : undefined}
        onSubmit={event => {
          event.preventDefault()
          if (!blocked) submit(null)
        }}
        {...dropHandlers(attachments)}
      >
        <div className="portal-composer-shell relative w-full rounded-[inherit]" ref={composer.anchor}>
          <div
            className={`group/composer-surface relative isolate z-4 grid grid-cols-[minmax(0,1fr)] grid-rows-[auto_1fr] overflow-hidden rounded-[inherit] transition-opacity duration-150 ease-out ${SURFACE_RING}`}
            data-slot="composer-surface"
          >
            <span aria-hidden className="portal-composer-edge" />
            <div
              aria-hidden
              className="pointer-events-none absolute inset-0 -z-10 rounded-[inherit] bg-(--composer-fill) transition-[background-color] duration-150 ease-out"
            />
            <div
              className="relative z-1 flex min-h-0 w-full flex-col gap-(--composer-row-gap) overflow-hidden rounded-[inherit] px-(--composer-surface-pad-x) py-(--composer-surface-pad-y) opacity-100 transition-opacity duration-200 ease-out"
              data-slot="composer-fade"
            >
              {body}
            </div>
          </div>
        </div>
      </form>
      <WorkingStatus busy={busy} />
      <CompletionList anchor={composer.anchor} completion={composer.completion} />
    </div>
  )

  if (voice.active)
    return card(
      <div className="portal-composer-body" data-slot="portal-composer-body" data-voice-active="">
        <VoiceStrip />
      </div>,
    )

  return card(
    <div
      className="portal-composer-body"
      data-dictating={dictating ? '' : undefined}
      data-empty={empty ? '' : undefined}
      data-expanded={grown || dictating ? '' : undefined}
      data-slot="portal-composer-body"
    >
      <AttachmentStrip attachments={attachments} />
      {!dictating && (
        <div className="portal-composer-add flex items-center" data-slot="composer-leading-actions">
          <AttachMenu
            attachments={attachments}
            className={`${GHOST_ICON_BTN} portal-composer-attach`}
            onLink={url => setText(text === '' ? url : `${text} ${url}`)}
          />
        </div>
      )}
      {(!dictating || !empty) && (
        <div
          className="portal-composer-field"
          onInputCapture={touch}
          onKeyDownCapture={touch}
          onPointerDownCapture={touch}
          ref={field}
        >
          <ComposerEditor
            ariaLabel={t.t('composer.messageHermes')}
            className={EDITOR}
            initial={composer.draft}
            onChange={composer.changed}
            onKeyDown={composer.keyDown}
            onLargePaste={attachments.pasteText}
            ref={editor}
          />
          {empty && !dictating && <PortalPlaceholder {...headline} />}
        </div>
      )}
      {dictating ? (
        <DictationStrip dictation={dictation} />
      ) : (
        <div className="portal-composer-tools" data-slot="composer-tools">
          <div className="portal-composer-model" data-slot="portal-composer-model-slot">
            {current !== null && model !== null && (
              <ModelMenu
                className={PILL}
                label={`Model · ${providerName(current.provider)}: ${current.model}`}
                open={models}
                picker={picker}
                testId="model-pill"
                tour={active}
              >
                <span className="portal-composer-model-name truncate">{model.name}</span>
              </ModelMenu>
            )}
            <EffortMenu
              className={PILL}
              key={picker.key}
              label={`${t.t('shell.modelOptions.effort')}: ${effortShort(effort)}`}
              picker={picker}
              testId="reasoning-pill"
            >
              <span>{effortShort(effort)}</span>
              <IconChevronDown
                aria-hidden
                className="portal-composer-pill-caret size-2.5 shrink-0 opacity-50"
              />
            </EffortMenu>
          </div>
          <div className="portal-composer-actions">
            <div className="portal-composer-voice" data-slot="portal-composer-voice">
              <Button
                aria-label={micLabel}
                aria-pressed={false}
                className={`${GHOST_ICON_BTN} portal-composer-mic`}
                onClick={() => {
                  touch()
                  dictation.toggle()
                }}
                size="icon"
                title={micLabel}
                type="button"
                variant="ghost"
              >
                <IconMicrophone aria-hidden className="size-3.5" />
              </Button>
              <VoiceOptionsMenu className={`${GHOST_ICON_BTN} portal-composer-voice-toggle`}>
                <Codicon name="chevron-down" size="0.75rem" />
              </VoiceOptionsMenu>
            </div>
            <div className="portal-composer-trail flex items-center" data-slot="composer-trailing-actions">
              {busy && route.steer && (
                <Button
                  aria-label={t.t('composer.steer')}
                  className={GHOST_ICON_BTN}
                  disabled={blocked}
                  onClick={() => submit('steer')}
                  size="icon"
                  title={t.t('composer.steer')}
                  type="button"
                  variant="ghost"
                >
                  <Codicon name="debug-step-over" size="0.875rem" />
                </Button>
              )}
              {busy && route.queue && (
                <Button
                  aria-label={t.t('composer.queueMessage')}
                  className={`${GHOST_ICON_BTN} portal-composer-queue`}
                  disabled={blocked}
                  onClick={() => submit('queue')}
                  size="icon"
                  title={t.t('composer.queueMessage')}
                  type="button"
                  variant="ghost"
                >
                  <Layers3 aria-hidden className="size-3.5" />
                </Button>
              )}
              {busy ? (
                <Button
                  aria-label={t.t('composer.stop')}
                  className={`${PRIMARY_ICON_BTN} portal-composer-stop`}
                  onClick={onStop}
                  type="button"
                >
                  <IconSquareFilled aria-hidden className="size-3.5" />
                </Button>
              ) : route.payload ? (
                <Button
                  aria-label={t.t('composer.send')}
                  className={`${PRIMARY_ICON_BTN} portal-composer-send`}
                  disabled={blocked}
                  type="submit"
                >
                  <Codicon name="arrow-up" size="1rem" />
                </Button>
              ) : (
                <Button
                  aria-label={t.t('composer.talkToHermes')}
                  className={`${PRIMARY_ICON_BTN} portal-composer-talk`}
                  disabled={!voice.available}
                  onClick={() => {
                    touch()
                    voice.toggle()
                  }}
                  type="button"
                >
                  <AudioLines aria-hidden className="size-3.5" />
                </Button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>,
  )
}
