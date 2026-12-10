/**
 * The page a window shows instead of a blank one when the app's page cannot load (a missing or
 * damaged bundle) or keeps crashing: what happened, where the log is, and the repair command.
 * The text is `main`'s.
 */

const escape = (text: string): string => text.replace(/[&<>"']/g, ch => `&#${ch.charCodeAt(0)};`)

export interface ErrorPage {
  readonly title?: string
  readonly description: string
  readonly code?: string
  readonly url?: string
}

export function errorPageUrl(page: ErrorPage): string {
  const title = escape(page.title ?? 'Hermes couldn’t start the desktop UI')
  const code = page.code === undefined ? '' : ` (<code>${escape(page.code)}</code>)`
  const url = page.url === undefined ? '' : `<p><code>${escape(page.url)}</code></p>`
  const html = `<!doctype html><html><head><meta charset="utf-8"><title>${title}</title>
<style>body{font:14px/1.5 system-ui,sans-serif;margin:48px;max-width:640px;color:#222;background:#f7f7f7}
@media (prefers-color-scheme:dark){body{color:#ddd;background:#111}}code{font-size:13px}</style></head>
<body><h1>${title}</h1><p>${escape(page.description)}${code}</p>${url}
<p>If this keeps happening, check <code>logs/desktop.log</code> and try
<code>hermes desktop --force-build</code>, then restart the app.</p></body></html>`
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`
}
