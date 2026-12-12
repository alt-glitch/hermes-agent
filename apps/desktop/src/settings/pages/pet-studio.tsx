/** The server owns the job. Opening a page or reconnecting only reads its progress. */
import type { PetStudio, PetTask } from '@hermes/wire'
import { useCallback, useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { PetSprite } from '../../windows/pet'
import { Button, Card, Note, Section } from '../blocks'
import { AppliesTo, useOpenSettings, useScopedConfig } from '../scope'
import './pet-studio.css'

const providers: Readonly<Record<string, string>> = {
  nous: 'Nous Portal',
  openai: 'OpenAI',
  'openai-codex': 'OpenAI (Codex)',
  openrouter: 'OpenRouter',
  krea: 'Krea',
}
const moods = ['idle', 'wave', 'jump', 'run', 'waiting', 'review', 'failed'] as const
type Run = (task: PetTask) => void

const Design = ({
  initial,
  run,
  busy,
}: {
  readonly initial: PetStudio
  readonly run: Run
  readonly busy: boolean
}) => {
  const { t } = useServices()
  const [name, setName] = useState(initial.name)
  const [prompt, setPrompt] = useState(initial.prompt)
  const [style, setStyle] = useState(initial.style)
  const [provider, setProvider] = useState(initial.provider)
  const [reference, setReference] = useState('')
  const [reading, setReading] = useState(false)
  const [error, setError] = useState('')
  const read = async (file?: File) => {
    setReference('')
    setError('')
    if (!file) return
    if (file.size > 6 * 1024 * 1024) {
      setError('Choose an image of at most 6 MiB.')
      return
    }
    setReading(true)
    try {
      setReference(new Uint8Array(await file.arrayBuffer()).toBase64())
    } catch {
      setError('Unable to read this image.')
    } finally {
      setReading(false)
    }
  }
  return (
    <>
      <label>
        {t.t('commandCenter.generatePet.namePlaceholder')}
        <input
          className="s-input"
          maxLength={80}
          value={name}
          onChange={e => setName(e.currentTarget.value)}
        />
      </label>
      <label>
        Description
        <textarea
          className="s-input"
          rows={3}
          placeholder={t.t('commandCenter.generatePet.placeholder')}
          maxLength={1000}
          value={prompt}
          onChange={e => setPrompt(e.currentTarget.value)}
        />
      </label>
      <div className="s-pet-options">
        <label>
          Style
          <select className="s-input" value={style} onChange={e => setStyle(e.currentTarget.value)}>
            <option value="pixel art">Pixel art</option>
            <option value="hand-drawn watercolor">Watercolor</option>
            <option value="soft plush toy">Plush toy</option>
            <option value="bold ink cartoon">Cartoon</option>
          </select>
        </label>
        <label>
          Image provider
          <select className="s-input" value={provider} onChange={e => setProvider(e.currentTarget.value)}>
            {Object.entries(providers).map(([id, title]) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label>
        Reference image (optional)
        <input
          type="file"
          accept="image/jpeg,image/png,image/webp"
          disabled={reading}
          onChange={e => void read(e.currentTarget.files?.[0])}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <Note>
        Generating four looks sends the description and any reference to {providers[provider]}. The provider
        may charge for each image.
      </Note>
      <div className="s-pet-actions">
        <Button
          tone="primary"
          disabled={busy || reading || !!error || !prompt.trim() || !name.trim()}
          onClick={() => run({ action: 'generate', name, prompt, style, provider, reference })}
        >
          {t.t('commandCenter.generatePet.generate')} 4 looks
        </Button>
      </div>
    </>
  )
}

const Choose = ({
  state,
  run,
  busy,
}: {
  readonly state: PetStudio
  readonly run: Run
  readonly busy: boolean
}) => {
  const { t } = useServices()
  const [choice, select] = useState(state.choice)
  return (
    <>
      <strong>Pick a look for {state.name}</strong>
      <div className="s-pet-looks">
        {state.drafts.map((value, i) => (
          <button type="button" key={i} aria-pressed={choice === i} onClick={() => select(i)}>
            <img src={'data:image/png;base64,' + value} alt={'Look ' + (i + 1)} />
          </button>
        ))}
      </div>
      <Note>
        Hatching sends the selected look to {providers[state.provider]} for eight animation images. Remix
        replaces these looks with four new ones. Each image may incur a charge.
      </Note>
      <div className="s-pet-actions">
        <Button tone="primary" disabled={busy} onClick={() => run({ action: 'hatch', choice })}>
          {t.t('commandCenter.generatePet.hatch')}
        </Button>
        <Button disabled={busy} onClick={() => run({ action: 'remix', choice })}>
          {t.t('commandCenter.generatePet.remix')}
        </Button>
      </div>
    </>
  )
}

const Preview = ({
  profile,
  state,
  run,
  busy,
}: {
  readonly profile: string
  readonly state: PetStudio
  readonly run: Run
  readonly busy: boolean
}) => {
  const { t } = useServices()
  const [mood, show] = useState<(typeof moods)[number]>('idle')
  return (
    <>
      <div className="s-pet-preview">
        <PetSprite profile={profile} slug="" preview={state.atlas} scale={0.8} mood={mood} />
        <strong>{state.name}</strong>
      </div>
      <div className="s-pet-actions">
        {moods.map(value => (
          <Button
            key={value}
            size="sm"
            tone={mood === value ? 'primary' : 'default'}
            onClick={() => show(value)}
          >
            {value}
          </Button>
        ))}
      </div>
      <Note>Adopt installs this pet in the selected profile and makes it your active companion.</Note>
      <div className="s-pet-actions">
        <Button tone="primary" disabled={busy} onClick={() => run({ action: 'adopt' })}>
          {t.t('commandCenter.generatePet.adopt')}
        </Button>
      </div>
    </>
  )
}

const Studio = ({ profile }: { readonly profile: string }) => {
  const { t, backends, settings } = useServices()
  const open = useOpenSettings()
  const [state, setState] = useState<PetStudio | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const version = useRef(0)
  const request = useCallback(
    async (task: PetTask) => {
      const current = ++version.current
      if (task.action !== 'status') setBusy(true)
      setError('')
      try {
        const client = await backends.client(profile)
        if (version.current !== current) return
        const next = await client.call('pets.studio', task)
        if (version.current !== current) return
        setState(next)
        if (task.action === 'adopt') {
          await settings.config(profile).load(profile)
          if (version.current === current) open('config:appearance', 'pet')
        }
      } catch (reason) {
        if (version.current === current) setError(reason instanceof Error ? reason.message : String(reason))
      } finally {
        if (version.current === current) setBusy(false)
      }
    },
    [backends, profile, settings, open],
  )
  const running = state?.stage === 'generating' || state?.stage === 'hatching'
  useEffect(() => {
    if (busy || error || (state && !running)) return
    const timer = setTimeout(() => void request({ action: 'status' }), state ? 1250 : 0)
    return () => clearTimeout(timer)
  }, [busy, error, state, running, request])
  useEffect(
    () => () => {
      version.current++
    },
    [],
  )
  const run: Run = task => {
    if (state && !busy) void request({ ...task, token: state.token })
  }
  return (
    <Section
      region
      title={t.t('commandCenter.generatePet.title')}
      aside={
        <Button onClick={() => open('config:appearance', 'pet')}>
          {t.t('settings.appearance.pet.chooseTitle')}
        </Button>
      }
    >
      <Card>
        <div className="s-pet-studio" data-stage={state?.stage}>
          {error && (
            <div role="alert">
              {error}{' '}
              <Button disabled={busy} onClick={() => void request({ action: 'status' })}>
                Refresh
              </Button>
            </div>
          )}
          {!state && !error && <Note>{t.t('commandCenter.pets.loading')}</Note>}
          {state && (
            <>
              {state.error && <div role="alert">{state.error}</div>}
              {state.stage === 'cancelled' && (
                <Note>Stopped. Your provider may still charge for images already requested.</Note>
              )}
              {running ? (
                <>
                  <strong role="status">
                    {state.stage === 'generating'
                      ? t.t('commandCenter.generatePet.generating')
                      : t.t('commandCenter.generatePet.hatching')}{' '}
                    {state.progress} / {state.total}
                  </strong>
                  <progress max={state.total} value={state.progress} />
                  <Note>
                    {providers[state.provider]} may take several minutes. You can leave this page and return
                    to check progress. Cancelling stops further requests.
                  </Note>
                  <div>
                    <Button disabled={busy} onClick={() => run({ action: 'cancel' })}>
                      {t.t('common.cancel')}
                    </Button>
                  </div>
                </>
              ) : (
                <>
                  {state.stage === 'preview' ? (
                    <Preview profile={profile} state={state} run={run} busy={busy} />
                  ) : state.drafts.length ? (
                    <Choose state={state} run={run} busy={busy} />
                  ) : (
                    <Design initial={state} key={state.token} run={run} busy={busy} />
                  )}
                  {state.stage !== 'empty' && (
                    <div>
                      <Button disabled={busy} tone="ghost" onClick={() => run({ action: 'discard' })}>
                        {t.t('commandCenter.generatePet.startOver')}
                      </Button>
                    </div>
                  )}
                </>
              )}
            </>
          )}
        </div>
      </Card>
    </Section>
  )
}

export const PetStudioPage = () => {
  const profile = useScopedConfig()
  return (
    <div className="s-stack">
      <AppliesTo />
      <Studio key={profile} profile={profile} />
    </div>
  )
}
