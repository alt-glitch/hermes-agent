import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { terminalDrop } from '../../workspace/terminal-drop'
import { holds } from './support/holds'

test('dropped POSIX paths stay single literal words even with quotes, spaces and expansions', () => {
  const name = fc
    .array(fc.constantFrom(..."/: .?a_'\\$#<>;&*(!)🐝"), { minLength: 1, maxLength: 30 })
    .map(chars => '/tmp/' + chars.join(''))
  holds(
    fc.property(fc.uniqueArray(name, { maxLength: 12 }), paths => {
      const { text } = terminalDrop('/bin/-bash', paths)
      // Parse only a sequence of fully quoted words separated by spaces.
      const words = [...text.matchAll(/'((?:[^']|'\\'')*)' /gu)]
      expect(words.map(match => match[0]).join('')).toBe(text)
      expect(words.map(match => match[1]?.replaceAll("'\\''", "'"))).toEqual(paths)
    }),
    500,
  )
})

test('terminal drops refuse control keys before any shell quoting and report printable names', () => {
  for (const shell of ['cmd', 'fish', 'zsh', 'pwsh', 'unknown']) {
    for (let code = 0; code <= 159; ++code) {
      if (code > 31 && code < 127) continue
      const path = '/a' + String.fromCharCode(code) + 'b'
      const { text, unsafe } = terminalDrop(shell, [path])
      expect(text).toBe('')
      expect(unsafe).toEqual(['/a\\x' + code.toString(16).padStart(2, '0') + 'b'])
    }
  }
})

test('non-POSIX shells use their own quoting and unsupported names stay out of the terminal', () => {
  expect(terminalDrop('fish', ["/a\\b'c"]).text).toBe("'/a\\\\b\\'c' ")
  expect(terminalDrop('tcsh', ['/a!b']).text).toBe("'/a\\!b' ")
  expect(terminalDrop('C:\\Program Files\\PowerShell\\pwsh.exe', ["C:\\a’b'c"]).text).toBe("'C:\\a’’b''c' ")
  expect(terminalDrop('cmd.exe', ['C:\\a%b', 'C:\\bad!'])).toEqual({
    text: '"C:\\a"^%"b" ',
    unsafe: [],
    unsupported: ['C:\\bad!'],
  })
  expect(terminalDrop('nu', ['/a/b', '/a/b', '/a b', '/a$HOME', '/a\\', '~home'])).toEqual({
    text: '/a/b ',
    unsafe: [],
    unsupported: ['/a b', '/a$HOME', '/a\\', '~home'],
  })
})
