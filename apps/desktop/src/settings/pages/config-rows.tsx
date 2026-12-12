/**
 * The config tabs' rows per sub-page, as data. Which keys a page shows, in what order, and the
 * choices of each select are main's (`constants.ts` SECTIONS, `config-subpages.ts`, and the
 * option lists its backend schema adds); the wire's schema carries types and defaults only.
 * Rows that are not one config key (the memory explainer, the read-aloud switch) are custom rows
 * drawn by the page modules beside this file.
 */

import type { FieldDef, OptionDef, RowDef } from '../fields'
import {
  BrowserProfileRow,
  DesktopRows,
  MemoryLayers,
  ReadAloudRow,
  VoiceShortcutHint,
} from './config-custom'
import { VoiceId, VoiceProvider, LiveKeyHint } from './voice-provider'
import { WakeSettings } from './wake-settings'

const sw = (key: string): FieldDef => ({ kind: 'switch', key })
const num = (key: string): FieldDef => ({ kind: 'number', key })
const text = (key: string): FieldDef => ({ kind: 'text', key })
const list = (key: string): FieldDef => ({ kind: 'list', key })
const pick = (
  key: string,
  options: readonly (string | OptionDef)[],
  extra: Partial<FieldDef> = {},
): FieldDef =>
  ({
    kind: 'select',
    key,
    options: options.map(option => (typeof option === 'string' ? { value: option } : option)),
    ...extra,
  }) as FieldDef

/** Main's built-in personalities (`hermes_cli/personality.py`), after "None". */
const PERSONALITIES = [
  'helpful',
  'concise',
  'technical',
  'creative',
  'teacher',
  'kawaii',
  'catgirl',
  'pirate',
  'shakespeare',
  'surfer',
  'noir',
  'uwu',
  'philosopher',
  'hype',
]

const timezones = (): readonly OptionDef[] => {
  const zones = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  return zones.map(zone => ({ value: zone, label: { literal: zone } }))
}

const EFFORTS = ['', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra']

export const CONFIG_ROWS: Readonly<Record<string, Readonly<Record<string, readonly RowDef[]>>>> = {
  'config:chat': {
    behavior: [
      pick('display.personality', [{ value: '', label: 'settings.config.none' }, ...PERSONALITIES]),
      {
        kind: 'select',
        key: 'timezone',
        options: timezones(),
        placeholder: 'settings.config.searchPlaceholder',
        variant: 'search',
      },
      sw('display.show_reasoning'),
    ],
    attachments: [pick('agent.image_input_mode', ['auto', 'native', 'text'])],
  },
  'config:workspace': {
    projects: [
      text('terminal.cwd'),
      sw('desktop.repo_scan_enabled'),
      list('desktop.repo_scan_roots'),
      list('desktop.repo_scan_exclude_paths'),
    ],
    shell: [sw('terminal.persistent_shell'), list('terminal.env_passthrough')],
    files: [pick('code_execution.mode', ['project', 'strict', 'off']), num('file_read_max_chars')],
  },
  'config:safety': {
    approvals: [
      pick('approvals.mode', ['manual', 'smart', 'off']),
      num('approvals.timeout'),
      sw('approvals.mcp_reload_confirm'),
      list('command_allowlist'),
    ],
    privacy: [sw('security.redact_secrets'), sw('security.allow_private_urls')],
    checkpoints: [sw('checkpoints.enabled')],
  },
  'config:browser': {
    profile: [{ kind: 'custom', render: () => <BrowserProfileRow /> }],
    network: [sw('browser.allow_private_urls'), sw('browser.auto_local_for_private_urls')],
  },
  'config:memory': {
    persistent: [
      { kind: 'custom', render: () => <MemoryLayers /> },
      sw('memory.memory_enabled'),
      sw('memory.user_profile_enabled'),
      { kind: 'number', key: 'memory.memory_char_limit', description: null },
      { kind: 'number', key: 'memory.user_char_limit', description: null },
      pick('memory.provider', [{ value: '', label: 'settings.config.builtinOnly' }], {
        description: { literal: 'Memory provider plugin' },
      }),
    ],
    context: [
      pick('context.engine', ['default', 'custom']),
      sw('compression.enabled'),
      num('compression.threshold'),
      sw('compression.codex_gpt55_autoraise'),
      num('compression.target_ratio'),
      num('compression.protect_last_n'),
      num('auxiliary.compression.timeout'),
    ],
  },
  'config:voice': {
    conversation: [
      { kind: 'custom', render: () => <ReadAloudRow /> },
      { kind: 'custom', render: () => <VoiceShortcutHint /> },
      pick('voice.voice_chat_mode', [
        { value: 'chained', label: { literal: 'Chained' } },
        { value: 'gpt-live', label: { literal: 'GPT-Live' } },
      ]),
      { kind: 'custom', render: () => <LiveKeyHint /> },
      { kind: 'custom', render: () => <VoiceId name="voice.gpt_live.voice" /> },
      text('voice.gpt_live.instructions'),
      num('voice.max_recording_seconds'),
      {
        kind: 'switch',
        key: 'voice.client_direct',
        label: { literal: 'Direct speech for older clients' },
        description: {
          literal:
            'Applies to clients that support direct provider access. This app keeps speech credentials on the Hermes host.',
        },
      },
      num('voice.silence_duration'),
      sw('voice.barge_in'),
      num('voice.barge_in_grace_seconds'),
      num('voice.barge_in_threshold_multiplier'),
      list('voice.stop_phrases'),
      { kind: 'custom', render: () => <WakeSettings /> },
    ],
    transcription: [
      sw('stt.enabled'),
      sw('stt.echo_transcripts'),
      { kind: 'custom', render: () => <VoiceProvider section="stt" /> },
      sw('stt.streaming'),
    ],
    speech: [{ kind: 'custom', render: () => <VoiceProvider section="tts" /> }, sw('voice.auto_tts')],
  },
  'config:advanced': {
    desktop: [
      { kind: 'custom', render: () => <DesktopRows /> },
      pick('updates.non_interactive_local_changes', ['stash', 'discard']),
    ],
    runtime: [
      num('agent.max_turns'),
      num('agent.api_max_retries'),
      pick('agent.service_tier', ['', 'normal', 'fast', 'auto', 'cold']),
    ],
    tools: [pick('agent.tool_use_enforcement', ['auto', 'always', 'never'])],
    terminal: [
      pick('terminal.backend', ['local', 'docker', 'ssh', 'singularity', 'modal', 'daytona']),
      num('terminal.timeout'),
      text('terminal.docker_image'),
      text('terminal.singularity_image'),
      text('terminal.modal_image'),
      text('terminal.daytona_image'),
    ],
    output: [
      num('tool_output.max_bytes'),
      num('tool_output.max_lines'),
      num('tool_output.max_line_length'),
      num('checkpoints.max_snapshots'),
    ],
  },
}

export { EFFORTS }
