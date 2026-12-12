/** Built-in source names remain recognizable in old histories after disconnecting.
 * An unknown source is not sufficient evidence that a chat arrived via messaging. */
const builtins: ReadonlyMap<string, string> = new Map(
  Object.entries({
    telegram: 'Telegram',
    discord: 'Discord',
    slack: 'Slack',
    teams: 'Microsoft Teams',
    mattermost: 'Mattermost',
    matrix: 'Matrix',
    signal: 'Signal',
    whatsapp: 'WhatsApp',
    whatsapp_cloud: 'WhatsApp',
    bluebubbles: 'iMessage',
    photon: 'Photon',
    homeassistant: 'Home Assistant',
    email: 'Email',
    sms: 'SMS',
    irc: 'IRC',
    line: 'LINE',
    simplex: 'SimpleX Chat',
    buzz: 'Buzz',
    ntfy: 'ntfy',
    raft: 'Raft',
    webhook: 'Webhook',
    api_server: 'API',
    googlechat: 'Google Chat',
    google_chat: 'Google Chat',
    weixin: 'WeChat',
    wecom: 'WeCom',
    qqbot: 'QQ',
    yuanbao: 'Yuanbao',
    dingtalk: 'DingTalk',
    feishu: 'Feishu',
  }),
)

const internal = new Set([
  'acp',
  'cli',
  'codex',
  'desktop',
  'gateway',
  'kanban',
  'local',
  'oneshot',
  'tui',
  'claude-code',
  'codex-cli',
  'a2a',
  'api',
  'cron',
  'push',
  'subagent',
  'tool',
  'web',
  'webapp',
])

export type PlatformLabels = ReadonlyMap<string, string>

export const platformDirectory = (
  platforms: readonly { name: string; label?: string; enabled: boolean }[],
) => {
  const labels = new Map(builtins)
  let enabled = false
  for (const row of platforms) {
    const name = row.name.trim().toLowerCase()
    if (!/^[a-z0-9_-]+$/.test(name) || internal.has(name)) continue
    if (!builtins.has(name)) labels.set(name, row.label?.trim() || name)
    if (row.enabled) enabled = true
  }
  return { labels, enabled }
}

export const messagingSource = (source: string, labels: PlatformLabels = builtins) => {
  const id = source.trim().toLowerCase()
  const label = labels.get(id)
  return label ? { id, label } : null
}
