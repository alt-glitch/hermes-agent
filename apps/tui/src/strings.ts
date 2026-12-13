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
