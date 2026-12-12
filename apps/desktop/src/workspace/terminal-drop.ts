// A drop pastes literal path arguments at the cursor. Shell quoting alone
// cannot protect a carriage return or Ctrl-U from a line editor.
const controls = /[\p{Cc}\p{Zl}\p{Zp}]/gu
const escapeControl = (char: string) => {
  const hex = char.charCodeAt(0).toString(16)
  return hex.length > 2 ? '\\u' + hex.padStart(4, '0') : '\\x' + hex.padStart(2, '0')
}

const argument = (path: string, shell: string): string | null => {
  if (shell.startsWith('pwsh') || shell.startsWith('powershell')) {
    // PowerShell also recognizes directional single quotation marks.
    return "'" + path.replace(/['‘’‚‛]/gu, '$&$&') + "'"
  }
  switch (shell) {
    case 'cmd':
      // Delayed expansion cannot reliably represent !. Keep each percent
      // outside the quoted parts to prevent environment substitutions.
      return /[!"]/.test(path) ? null : '"' + path.replaceAll('%', '"^%"') + '"'
    case 'fish':
      return "'" + path.replace(/[\\']/g, '\\$&') + "'"
    case 'csh':
    case 'tcsh':
      return "'" + path.replaceAll('!', '\\!').replaceAll("'", "'\\''") + "'"
    case 'ash':
    case 'bash':
    case 'dash':
    case 'ksh':
    case 'mksh':
    case 'sh':
    case 'zsh':
      return "'" + path.replaceAll("'", "'\\''") + "'"
    default:
      return /^[\w./:][\w./:-]*$/.test(path) ? path : null
  }
}

export const terminalDrop = (shell: string, paths: readonly string[]) => {
  const program = shell
    .toLowerCase()
    .replace(/^.*[\\/]/, '')
    .replace(/^-/, '')
    .replace(/\.exe$/, '')
  const unsafe: string[] = []
  const unsupported: string[] = []
  const words: string[] = []
  for (const path of new Set(paths)) {
    if (!path) continue
    const printable = path.replace(controls, escapeControl)
    if (printable !== path) {
      unsafe.push(printable)
      continue
    }
    const word = argument(path, program)
    if (word === null) unsupported.push(path)
    else words.push(word)
  }
  return { text: words.length ? words.join(' ') + ' ' : '', unsafe, unsupported }
}
