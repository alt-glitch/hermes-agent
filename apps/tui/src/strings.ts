/**
 * The words this terminal shows, by the keys of `main`'s TUI catalogs (`locales/<lang>.tui.yaml`, flat dotted
 * keys with positional `{0}` placeholders), so a person's `display.language` translates them with the packs
 * `main` ships. English is the default and the fallback for a key a pack lacks.
 */

const EN = {
  'help.quickHelp': '? quick help',
  'help.quickHelpTail': '  ·  type /help for the full panel  ·  backspace to dismiss',
  'help.commonCommands': 'Common commands',
  'help.hotkeys': 'Hotkeys',
  'help.commands.help': 'full list of commands + hotkeys',
  'help.commands.clear': 'start a new session',
  'help.commands.resume': 'switch live or resume past sessions',
  'help.commands.details': 'control transcript detail level',
  'help.commands.copy': 'copy selection or last assistant message',
  'help.commands.quit': 'exit hermes',
  'hints.ctrlCMac': 'clear draft / interrupt / exit',
  'hints.exit': 'exit',
  'hints.openEditor': 'open $EDITOR (Alt+G fallback for VSCode/Cursor)',
  'hints.discardDraft': 'discard draft (recall with ↑)',
  'hints.rewindPicker': 'empty composer, idle: Esc then Esc browses earlier prompts to edit (/rewind)',
  'hints.applyCompletion': 'apply completion',
  'hints.arrows': 'completions / queue edit / history',
  'hints.pasteExpand': 'expand / collapse a pasted-text chip (sent pastes when the composer has none)',
  'hints.homeEnd': 'home / end of line',
  'hints.undoRedo': 'undo / redo input edits',
  'hints.deleteWord': 'delete word',
  'hints.killLine': 'kill to line start / end (repeat across lines)',
  'hints.newline': 'insert newline',
  'hints.shell': 'run a shell command (e.g. !ls, !git status)',
  'hints.interpolate': 'interpolate shell output inline (e.g. "branch is {!git branch --show-current}")',
  'slashCmd.core.help.tuiSection': 'TUI',
  'slashCmd.core.help.detailsGlobal': 'set global agent detail visibility mode',
  'slashCmd.core.help.fortune': 'show a random or daily local fortune',
  'slashCmd.core.clear.switchSessions': 'switch sessions',
  'slashCmd.core.clear.newSessionStarted': 'new session started',
  'slashCmd.core.clear.previousKeptRunning':
    'new session started · the previous one keeps running in the background (Ctrl+X to switch)',
  'slashCmd.core.clear.cancelLabel': 'No, keep going',
  'slashCmd.core.clear.confirmNew': 'Yes, start a new session',
  'slashCmd.core.clear.confirmClear': 'Yes, clear the session',
  'slashCmd.core.clear.detail': 'This ends the current conversation and clears the transcript.',
  'slashCmd.core.clear.titleNew': 'Start a new session?',
  'slashCmd.core.clear.titleClear': 'Clear the current session?',
  'session.lifecycle.interruptBeforeSwitch': 'interrupt the current turn before trying to {0}',
  'slashCmd.session.skin.current': 'skin: {0}',
  'slashCmd.session.skin.defaultValue': 'default',
  'slashCmd.session.skin.switched': 'skin → {0}',
  'slashCmd.session.theme.current': 'theme: {0}',
  'slashCmd.session.theme.switched': 'theme → {0}',
  'slashCmd.session.theme.usage': 'usage: /theme [auto|light|dark]',
  'slashCmd.core.fortune.usage': 'usage: /fortune [random|daily]',
  'slash.retired': '`/{0}` is now `/{1}`.',
  'slashCmd.core.density.usage': 'usage: /verbose density [on|off|toggle]',
  'slashCmd.core.focus.statusOn': 'focus view on — only your prompt and the final response',
  'slashCmd.core.focus.statusOff': 'focus view off',
  'slashCmd.core.focus.usage': 'usage: /verbose focus [on|off|status]',
  'slashCmd.core.focus.enabled': 'focus view enabled — just your prompt and the final response',
  'slashCmd.core.focus.disabled': 'focus view disabled',
  'slashCmd.core.density.state': 'density {0}',
  'slashCmd.core.details.usage':
    'usage: /verbose details [hidden|collapsed|expanded|cycle]  or  /verbose details <section> [hidden|collapsed|expanded|reset]',
  'slashCmd.session.voice.disabled': 'Voice mode disabled.',
  'slashCmd.session.voice.enabled': 'Voice mode enabled',
  'slashCmd.session.voice.off': 'OFF',
  'slashCmd.session.voice.offHint': '  /voice off  to disable voice mode',
  'slashCmd.session.voice.on': 'ON',
  'slashCmd.session.voice.recordHint': '  {0} to start/stop recording',
  'slashCmd.session.voice.statusMode': '  Mode:       {0}',
  'slashCmd.session.voice.statusRecordKey': '  Record key: {0}',
  'slashCmd.session.voice.statusTitle': 'Voice Mode Status',
  'slashCmd.session.voice.statusTts': '  TTS:        {0}',
  'slashCmd.session.voice.enabledWithTts': 'Voice mode enabled (TTS enabled)',
  'slashCmd.session.voice.ttsDisabled': 'Voice TTS disabled.',
  'slashCmd.session.voice.ttsEnabled': 'Voice TTS enabled.',
  'slashCmd.session.voice.ttsHint': '  /voice tts  to toggle speech output',
  'gatewayMsg.voice.stopPhrase': 'voice: stop phrase — voice chat ended',
  'gatewayMsg.voice.noSpeechLimit': 'voice: no speech detected 3 times, continuous mode stopped',
  'session.main.voiceRec': '● REC',
  'session.main.voiceStt': '◉ STT',
  'session.main.voiceOn': 'voice on',
  'session.main.voiceOff': 'voice off',
  'session.main.voiceTtsSuffix': ' [tts]',
  'slashCmd.wake.usage': 'usage: /wake [on|off|status]',
  'slashCmd.wake.notStarted': 'wake: not started — {0}',
  'slashCmd.wake.forPhrase': 'for “{0}”',
  'slashCmd.wake.listening': 'wake: listening{0}',
  'slashCmd.wake.off': 'wake: off{0} · /wake on to arm',
  'slashCmd.wake.enabledInConfig': 'enabled in config',
  'slashCmd.wake.disabledInConfig': 'disabled in config',
  'slashCmd.wake.listenerOff': 'wake: listener off{0}',
  'slashCmd.wake.notRunning': 'not running',
  'slashCmd.wake.nothingToStop': 'wake: nothing to stop — {0}{1}',
  'gatewayMsg.wake.otherProfile': "wake phrase for profile '{0}' — run: hermes -p {0} --tui",
  'session.common.interpolationFailed': 'not sent: {!…} could not run ({0}) — input retained',
  'content.fortunes.fortune01': 'you are one clean refactor away from clarity',
  'content.fortunes.fortune02': 'a tiny rename today prevents a huge bug tomorrow',
  'content.fortunes.fortune03': 'your next commit message will be immaculate',
  'content.fortunes.fortune04': 'the edge case you are ignoring is already solved in your head',
  'content.fortunes.fortune05': 'minimal diff, maximal calm',
  'content.fortunes.fortune06': 'today favors bold deletions over new abstractions',
  'content.fortunes.fortune07': 'the right helper is already in your codebase',
  'content.fortunes.fortune08': 'you will ship before overthinking catches up',
  'content.fortunes.fortune09': 'tests are about to save your future self',
  'content.fortunes.fortune10': 'your instincts are correctly suspicious of that one branch',
  'content.legendaryFortunes.legendary01': 'legendary drop: one-line fix, first try',
  'content.legendaryFortunes.legendary02': 'legendary drop: every flaky test passes cleanly',
  'content.legendaryFortunes.legendary03': 'legendary drop: your diff teaches by itself',
  'content.faces.face01': '(｡•́︿•̀｡)',
  'content.faces.face02': '(◔_◔)',
  'content.faces.face03': '(¬‿¬)',
  'content.faces.face04': '( •_•)>⌐■-■',
  'content.faces.face05': '(⌐■_■)',
  'content.faces.face06': '(´･_･`)',
  'content.faces.face07': '◉_◉',
  'content.faces.face08': '(°ロ°)',
  'content.faces.face09': '( ˘⌣˘)♡',
  'content.faces.face10': 'ヽ(>∀<☆)☆',
  'content.faces.face11': '٩(๑❛ᴗ❛๑)۶',
  'content.faces.face12': '(⊙_⊙)',
  'content.faces.face13': '(¬_¬)',
  'content.faces.face14': '( ͡° ͜ʖ ͡°)',
  'content.faces.face15': 'ಠ_ಠ',
  'slashCmd.session.indicator.current': 'indicator: {0}',
  'slashCmd.session.indicator.switched': 'indicator → {0}',
  'slashCmd.session.indicator.usage': 'usage: /statusbar indicator [{0}]',
  'libText.terminalSetup.mustRunLocally':
    '{0} terminal setup must be run on the local machine, not inside an SSH session.',
  'libText.terminalSetup.settingsPathUnknown': 'Could not determine {0} settings path on this platform.',
  'libText.terminalSetup.keybindingsNotArray': '{0} keybindings.json is not a JSON array: {1}',
  'libText.terminalSetup.readFailed': 'Failed to read {0} keybindings: {1}',
  'libText.terminalSetup.conflicts': 'Existing terminal keybindings would conflict in {0}: {1}',
  'libText.terminalSetup.alreadyConfigured': '{0} terminal keybindings already configured.',
  'libText.terminalSetup.addedOne': 'Added {0} {1} terminal keybinding',
  'libText.terminalSetup.addedOther': 'Added {0} {1} terminal keybindings',
  'libText.terminalSetup.migratedOne': 'migrated {0} legacy binding to CSI u encoding',
  'libText.terminalSetup.migratedOther': 'migrated {0} legacy bindings to CSI u encoding',
  'libText.terminalSetup.summaryIn': '{0} in {1}',
  'libText.terminalSetup.configureFailed': 'Failed to configure {0} terminal shortcuts: {1}',
  'libText.terminalSetup.noSupportedIde':
    'No supported IDE terminal detected. Supported: VS Code, Cursor, Windsurf.',
  'libText.terminalParity.ideSetup':
    'Detected {0} terminal · run /terminal-setup for best Cmd+Enter / undo parity',
  'slashCmd.core.terminalSetup.usage': 'usage: /terminal-setup [auto|vscode|cursor|windsurf]',
  'slashCmd.core.terminalSetup.restartIde': 'restart the IDE terminal for the new keybindings to take effect',
  'slashCmd.core.terminalSetup.failed': 'terminal setup failed: {0}',
  'slashCmd.core.battery.statusLive': 'battery indicator {0} — currently {1} {2}%',
  'slashCmd.core.battery.statusNoBattery': 'battery indicator {0} — no battery detected on this machine',
  'slashCmd.core.battery.state': 'battery indicator {0}',
  'slashCmd.core.battery.usage': 'usage: /statusbar battery [on|off|status]',
  'slashCmd.core.update.exiting': 'exiting TUI to run update...',
  'slashCmd.core.mouse.usage': 'usage: /mouse [on|off|toggle|wheel|buttons|all]',
  'slashCmd.core.mouse.tracking': 'mouse tracking {0}',
  'session.handoff.launching': 'launching `hermes {0}`…',
  'session.handoff.launchError': 'error launching hermes: {0}',
  'session.handoff.exitedWithCode': 'hermes {0} exited with code {1}',
  'slashCmd.setup.setup.done': 'setup complete — starting session…',
  'slashCmd.debug.themeInfo.panelTitle': 'Theme',
  'slashCmd.debug.themeInfo.unset': '(unset)',
  'slashCmd.debug.themeInfo.detectedMode': 'detected mode',
  'slashCmd.debug.themeInfo.light': 'light',
  'slashCmd.debug.themeInfo.dark': 'dark',
  'slashCmd.debug.mem.panelTitle': 'Memory',
  'slashCmd.debug.mem.heapUsed': 'heap used',
  'slashCmd.debug.mem.heapTotal': 'heap total',
  'slashCmd.debug.mem.external': 'external',
  'slashCmd.debug.mem.arrayBuffers': 'array buffers',
  'slashCmd.debug.mem.rss': 'rss',
  'slashCmd.debug.mem.uptime': 'uptime',
  'slashCmd.debug.mem.seconds': '{0}s',
  'slashCmd.debug.heapdump.writing': 'writing heap dump (heap {0} · rss {1})…',
  'slashCmd.debug.heapdump.failed': 'heapdump failed: {0}',
  'slashCmd.debug.heapdump.heapPath': 'heapdump: {0}',
  'slashCmd.debug.heapdump.diagPath': 'diagnostics: {0}',
} as const

/** Words this terminal has that `main`'s catalogs do not (English only until a pack names them). */
const OWN = {
  'own.find': 'find in this conversation',
  'own.sessions': 'browse and search every conversation',
  'own.work': 'background processes and agents',
  'own.history': 'search earlier prompts',
  'own.details': 'tool results folded / in full / hidden',
  'own.suspend': 'suspend (fg brings it back)',
  'own.takeBack': 'empty composer: take your last message back to edit',
  'own.voiceFirst': 'enable voice mode first: /voice on',
  'own.recording': 'recording · {0} to stop',
  'own.noSpeech': 'voice: no speech heard',
  // main's classic prompt (cli.voice.interjection): the person talked over the answer
  'own.interjection': '🎤 Voice interjection — interrupting…',
  'own.voiceFailed': 'voice: {0}',
  // main's Ink-only commands this version of the terminal leaves out (contracts/intended/REASONS.md)
  'own.notBuilt': '`/{0}` is not in this version of the terminal.\n{1}',
  'own.insteadConnectors': 'Manage connector accounts with `hermes connectors` or in the desktop.',
  'own.insteadReplay': "This session's subagents, running and finished: /agents.",
  'own.insteadWidgets': 'Widget apps are not loaded here; nothing in tui-widgets was changed.',
} as const

const ALL = { ...EN, ...OWN }
export type StringKey = keyof typeof ALL

export class Strings {
  constructor(
    /** The language's pack: key to text, as `locales/<lang>.tui.yaml` holds it. Empty: English. */
    private readonly pack: ReadonlyMap<string, string> = new Map(),
  ) {}

  t(key: StringKey, ...args: readonly (string | number)[]): string {
    const raw = this.pack.get(key) ?? ALL[key]
    return raw.replace(/\{(\d+)\}/g, (_, i: string) => String(args[Number(i)] ?? ''))
  }
}

const FORTUNES = Array.from(
  { length: 10 },
  (_, i) => `content.fortunes.fortune${String(i + 1).padStart(2, '0')}`,
)
const LEGENDARY = [
  'content.legendaryFortunes.legendary01',
  'content.legendaryFortunes.legendary02',
  'content.legendaryFortunes.legendary03',
]
const isKey = (key: string): key is StringKey => key in ALL

/** main's Ink fortune for a number: every 20th is a legendary one (`ui-tui/src/content/fortunes.ts`). */
export function fortune(s: Strings, n: number): string {
  const rare = n % 20 === 0
  const bag = (rare ? LEGENDARY : FORTUNES).filter(isKey)
  const key = bag[n % bag.length]
  return `${rare ? '🌟' : '🔮'} ${key === undefined ? '' : s.t(key)}`
}

/** The day's fortune for a conversation: the same all day (FNV-1a over the id and the date, as main's). */
export function dailyNumber(seed: string, day: string): number {
  return (
    [...`${seed || 'anon'}|${day}`].reduce((h, c) => Math.imul(h ^ c.charCodeAt(0), 16777619), 2166136261) >>>
    0
  )
}

/** main's kaomoji busy faces, in the language's pack when it has them. */
export function faces(s: Strings): string[] {
  return Array.from({ length: 15 }, (_, i) => `content.faces.face${String(i + 1).padStart(2, '0')}`)
    .filter(isKey)
    .map(key => s.t(key))
}
