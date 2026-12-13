/**
 * Share or load a map as one code. The field opens holding this map's code (copy it to share); paste
 * another and Load to view someone else's map in place of yours.
 */

import { type Icon, IconCheck, IconCopy, IconUpload } from '@tabler/icons-react'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '../ui/dialog'
import { PixelIcon, pixelForTabler, useIconShell } from '../ui/pixel-icon'

/** A Tabler glyph, or under the portal shell its pixel twin. */
const Glyph = ({
  icon: Classic,
  alias,
  className,
}: {
  readonly icon: Icon
  readonly alias: string
  readonly className: string
}) => {
  const pixel = useIconShell() === 'portal' ? pixelForTabler(alias) : null
  return pixel !== null ? (
    <PixelIcon aria-hidden className={className} height={24} name={pixel} width={24} />
  ) : (
    <Classic aria-hidden className={className} />
  )
}

const CopyCode = ({ text }: { readonly text: string }) => {
  const { bridge, t } = useServices()
  const [copied, setCopied] = useState(false)
  const reset = useRef<number | null>(null)
  useEffect(
    () => () => {
      if (reset.current !== null) window.clearTimeout(reset.current)
    },
    [],
  )
  const copy = () => {
    bridge.send('clipboard.writeText', { text })
    setCopied(true)
    if (reset.current !== null) window.clearTimeout(reset.current)
    reset.current = window.setTimeout(() => setCopied(false), 1500)
  }
  const label = copied ? t.t('starmap.copied') : t.t('starmap.copy')
  return (
    <button
      aria-label={label}
      className="absolute right-1.5 top-1.5 inline-flex h-5 items-center gap-0 rounded-md px-1 text-[0.75rem] text-muted-foreground opacity-0 transition-opacity hover:bg-accent hover:text-foreground hover:opacity-100 focus-visible:opacity-100 group-hover/code:opacity-100"
      onClick={copy}
      title={label}
      type="button"
    >
      <Glyph alias={copied ? 'Check' : 'Copy'} className="size-3" icon={copied ? IconCheck : IconCopy} />
    </button>
  )
}

export const ShareControls = ({
  code: own,
  imported,
  onImport,
  onReset,
}: {
  /** This map's code. */
  readonly code: string
  /** The map shown came from a pasted code. */
  readonly imported: boolean
  /** Load a pasted code; the error to show, or null when it loaded. */
  readonly onImport: (code: string) => string | null
  readonly onReset: () => void
}) => {
  const { t } = useServices()
  const [open, setOpen] = useState(false)
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | null>(null)
  const code = value.trim()
  const load = () => {
    if (!code) {
      setError(t.t('starmap.importEmpty'))
      return
    }
    const failure = onImport(code)
    setError(failure)
    if (failure === null) setOpen(false)
  }
  return (
    <div className="flex items-center gap-1">
      {imported && (
        <Button
          className="text-muted-foreground hover:text-foreground"
          onClick={onReset}
          size="xs"
          variant="text"
        >
          {t.t('starmap.resetToMine')}
        </Button>
      )}
      <Dialog
        onOpenChange={next => {
          setOpen(next)
          setError(null)
          if (next) setValue(own)
        }}
        open={open}
      >
        <DialogTrigger asChild>
          <Button
            aria-label={t.t('starmap.shareTitle')}
            className="text-muted-foreground hover:text-foreground"
            size="icon"
            title={t.t('starmap.shareTitle')}
            variant="ghost"
          >
            <Glyph alias="Upload" className="size-3.5" icon={IconUpload} />
          </Button>
        </DialogTrigger>
        <DialogContent className="max-w-md" closeLabel={t.t('common.close')}>
          <DialogHeader>
            <DialogTitle>{t.t('starmap.shareTitle')}</DialogTitle>
            <DialogDescription>{t.t('starmap.shareHint')}</DialogDescription>
          </DialogHeader>
          <div className="group/code relative">
            <textarea
              aria-label={t.t('starmap.shareTitle')}
              className="h-24 w-full resize-none rounded-md bg-foreground/5 p-2.5 pr-9 font-mono text-xs leading-relaxed break-all text-muted-foreground/90 transition placeholder:text-muted-foreground/50 focus-visible:outline-hidden focus-visible:text-foreground focus-visible:ring-1 focus-visible:ring-ring/40"
              onChange={event => {
                setValue(event.target.value)
                setError(null)
              }}
              placeholder={t.t('starmap.sharePlaceholder')}
              spellCheck={false}
              value={value}
            />
            {code !== '' && <CopyCode text={value} />}
          </div>
          {error !== null && <p className="text-[0.7rem] text-destructive">{error}</p>}
          <Button
            className="w-full"
            disabled={code === '' || code === own.trim()}
            onClick={load}
            type="button"
          >
            {t.t('starmap.importBtn')}
          </Button>
        </DialogContent>
      </Dialog>
    </div>
  )
}
