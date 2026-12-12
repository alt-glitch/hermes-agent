import type { AddMcp } from '@hermes/wire'
import { useState } from 'react'

import type { ServerDraft } from '../app/deep-links'
import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { DialogDescription, DialogTitle } from '../ui/dialog'
import { Input } from '../ui/input'
import { Switch } from '../ui/switch'
import { Textarea } from '../ui/textarea'

interface Props {
  readonly draft: ServerDraft | null
  readonly profile: string
  readonly revision: string
  readonly disabled: boolean
  readonly onAdd: (params: AddMcp) => void
}

/** Each line is a single argv element. Neither the UI nor Hermes runs it through a shell. */
const lines = (raw: string) => raw.split(/\r?\n/).filter(line => line.trim() !== '')

const pairs = (raw: string) => {
  const parsed = new Map<string, string>()
  for (const line of lines(raw)) {
    const index = line.indexOf('=')
    const key = line.slice(0, index).trim()
    if (index < 1 || !key || parsed.has(key)) return null
    parsed.set(key, line.slice(index + 1))
  }
  return Object.fromEntries(parsed)
}

const entriesText = (value?: Readonly<Record<string, string>>) =>
  Object.entries(value ?? {})
    .map(([name, text]) => name + '=' + text)
    .join('\n')

export const McpAdd = ({ profile, revision, disabled, onAdd, draft }: Props) => {
  const { t, backends } = useServices()
  const [local, setLocal] = useState(!draft?.url)
  const [oauth, setOauth] = useState(draft?.oauth ?? false)
  const [enabled, setEnabled] = useState(!draft)
  const [name, setName] = useState(draft?.name ?? '')
  const [command, setCommand] = useState(draft?.command ?? '')
  const [args, setArgs] = useState(draft?.args?.join('\n') ?? '')
  const [env, setEnv] = useState(entriesText(draft?.env))
  const [url, setUrl] = useState(draft?.url ?? '')
  const [headers, setHeaders] = useState(entriesText(draft?.headers))
  const [consent, confirm] = useState(!draft)
  const entries = pairs(local ? env : headers)
  const ready = consent && !disabled && entries !== null && name.trim() && (local ? command : url).trim()
  return (
    <>
      <DialogTitle>{t.t(draft ? 'settings.mcp.deepLinkTitle' : 'connectorsPage.add.title')}</DialogTitle>
      <DialogDescription>
        {draft && (
          <>
            {t.t('settings.mcp.deepLinkDescription')}
            <br />
          </>
        )}
        {t.t('skills.configuringProfile')} · {profile} · {backends.connection}
      </DialogDescription>
      <form
        className="grid gap-3 text-xs"
        onSubmit={event => {
          event.preventDefault()
          if (!ready || !entries) return
          const connection = local
            ? { command: command.trim(), args: lines(args), env: entries }
            : { url: url.trim(), headers: entries, oauth }
          onAdd({ name: name.trim(), revision, enabled, ...connection })
        }}
      >
        <label className="grid gap-1">
          {t.t('connectorsPage.add.name')}
          <Input
            name="name"
            value={name}
            required
            onChange={e => setName(e.currentTarget.value)}
            placeholder="notes"
          />
        </label>
        <label className="grid gap-1">
          {t.t('connectorsPage.add.type')}
          <select
            name="transport"
            className="bg-muted rounded-sm p-2"
            value={local ? 'stdio' : 'http'}
            onChange={e => setLocal(e.currentTarget.value === 'stdio')}
          >
            <option value="stdio">{t.t('connectorsPage.add.typeStdio')}</option>
            <option value="http">{t.t('connectorsPage.add.typeHttp')}</option>
          </select>
        </label>
        {local ? (
          <>
            <label className="grid gap-1">
              {t.t('connectorsPage.add.command')}
              <Input
                name="command"
                value={command}
                required
                onChange={e => setCommand(e.currentTarget.value)}
                placeholder="npx"
              />
            </label>
            <label className="grid gap-1">
              {t.t('connectorsPage.add.args')} · one per line
              <Textarea
                name="args"
                rows={3}
                value={args}
                onChange={e => setArgs(e.currentTarget.value)}
                placeholder={'-y\n@modelcontextprotocol/server-filesystem\n/path/to/dir'}
              />
            </label>
          </>
        ) : (
          <>
            <label className="grid gap-1">
              {t.t('connectorsPage.add.url')}
              <Input
                name="url"
                type="url"
                value={url}
                required
                onChange={e => setUrl(e.currentTarget.value)}
                placeholder="https://example.org/mcp"
              />
            </label>
            <label className="flex items-center gap-2">
              <Switch checked={oauth} onCheckedChange={setOauth} size="xs" />
              {t.t('connectorsPage.add.authOauth')}
            </label>
          </>
        )}
        <label className="grid gap-1">
          {t.t(local ? 'connectorsPage.add.envVars' : 'connectorsPage.add.headers')} · KEY=value
          <Textarea
            name={local ? 'env' : 'headers'}
            rows={2}
            value={local ? env : headers}
            onChange={e => (local ? setEnv : setHeaders)(e.currentTarget.value)}
            placeholder={local ? 'NOTES_TOKEN=${NOTES_TOKEN}' : 'Authorization=Bearer ${NOTES_TOKEN}'}
          />
          Use one entry per line. Store credentials in the agent’s .env and refer to them with {'${NAME}'}.
        </label>
        {entries === null && (
          <p className="cap-error" role="alert">
            Each entry needs a unique name and an equals sign.
          </p>
        )}
        <label className="flex items-center gap-2">
          <Switch checked={enabled} onCheckedChange={setEnabled} size="xs" />
          {t.t('connectorsPage.dialog.appSwitch', { name: name || 'MCP' })}
        </label>
        {local && <p>{t.t('settings.mcp.deepLinkStdioWarning')}</p>}
        {draft && (
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              name="consent"
              checked={consent}
              onChange={event => confirm(event.currentTarget.checked)}
            />
            I reviewed the server configuration and trust its source.
          </label>
        )}
        <Button type="submit" disabled={!ready}>
          {t.t('settings.mcp.deepLinkConfirm')}
        </Button>
      </form>
    </>
  )
}
