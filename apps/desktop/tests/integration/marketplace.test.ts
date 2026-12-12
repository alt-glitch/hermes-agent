import { expect, test } from 'bun:test'
import { ThemeMarketplace } from '../../main/themes/marketplace.ts'
import { themeColors } from '../../main/themes/colors.ts'
import { cssPair, vsix } from './fixtures/themes.ts'

const asset = 'https://paint.gallerycdn.vsassets.io/example.vsix'
const gallery = (source = asset) =>
  Response.json({
    results: [
      {
        extensions: [
          {
            publisher: { publisherName: 'paint' },
            extensionName: 'one',
            displayName: 'Sunset',
            versions: [{ files: [{ assetType: 'Microsoft.VisualStudio.Services.VSIXPackage', source }] }],
          },
          { publisher: { publisherName: 'paint' }, extensionName: 'other', displayName: 'File Icons' },
        ],
      },
    ],
  })

test('only color themes are listed and only projected colors survive paired JSONC variants', async () => {
  const market = new ThemeMarketplace(async url => (url.href === asset ? new Response(vsix()) : gallery()))
  expect(await market.search('sunset', 1)).toEqual([{ id: 'paint.one', label: 'Sunset' }])
  const theme = await market.fetchTheme('paint.one')
  expect(theme.colors.background).toBe('#ffffcc')
  expect(theme.colors.primary).toBe('#0048AA')
  expect(theme.darkColors.background).toBe('#101820')
  expect(theme.darkColors.primary).toBe('#ffffff')
  expect(JSON.stringify(theme)).not.toContain('url(')
  await expect(market.fetchTheme('different.name')).rejects.toThrow('not found')
})

test('the Marketplace never follows a redirect outside the gallery CDN', async () => {
  const urls: string[] = []
  const market = new ThemeMarketplace(async url => {
    urls.push(url.href)
    return url.href === asset ? Response.redirect('https://untrusted.invalid/download') : gallery()
  })
  await expect(market.fetchTheme('paint.one')).rejects.toThrow('address')
  expect(urls).toHaveLength(2)
})

test('search cancellation belongs to one window and shutdown ends all requests', async () => {
  const stopped: number[] = []
  let index = 0
  const market = new ThemeMarketplace(
    (_url, { signal }) =>
      new Promise((_resolve, reject) => {
        const id = ++index
        signal?.addEventListener('abort', () => {
          stopped.push(id)
          reject(new Error('stopped'))
        })
      }),
  )
  const older = market.search('first', 1)
  const peer = market.search('peer', 2)
  const latest = market.search('second', 1)
  const pending = Promise.allSettled([older, peer, latest])
  expect(stopped).toEqual([1])
  market.close()
  expect((await pending).map(outcome => outcome.status)).toEqual(['rejected', 'rejected', 'rejected'])
  expect(stopped.toSorted()).toEqual([1, 2, 3])
})

test('invalid, excessive and corrupted archives cannot provide a palette', async () => {
  const signal = new AbortController().signal
  const colors = (zip: Buffer) => themeColors(zip, signal)
  await expect(colors(Buffer.from('not a zip'))).rejects.toThrow('VSIX')
  const tampered = vsix({ 'color.json': cssPair['light.json'] })
  const directory = tampered.lastIndexOf(Buffer.from('PK\x01\x02'))
  tampered.writeUInt32LE(0, directory + 16)
  await expect(colors(tampered)).rejects.toThrow('no supported')
  const large = 16 * 1024 * 1024 + 1
  expect((await colors(vsix({ 'bad.json': large, ...cssPair }))).colors.background).toBe('#ffffcc')
  await expect(
    colors(vsix({ '1.json': large, '2.json': large, '3.json': large, '4.json': large, ...cssPair })),
  ).rejects.toThrow('no supported')
  const many = Object.fromEntries(Array.from({ length: 64 }, (_, i) => [i + '.json', '{}']))
  await expect(colors(vsix({ ...many, ...cssPair }))).rejects.toThrow('no supported')
  await expect(colors(vsix({ '../escaped.json': cssPair['light.json'] }))).rejects.toThrow('no supported')
})

const terminalTokens = {
  'terminal.ansiBlack': '#222',
  'terminal.ansiWhite': '#eee',
  'terminal.ansiBlue': '#00f',
  'terminal.ansiRed': '#f00',
  'terminal.ansiGreen': '#0f0',
  'terminal.ansiMagenta': '#f0f',
  'terminal.ansiYellow': '#ff0',
  'terminal.ansiCyan': '#0ff',
  'terminal.selectionBackground': '#aabbcc80',
  'terminalCursor.foreground': '#fff8',
  'terminal.ansiBrightBlue': 'invalid',
}
const file = (colors: Record<string, string>) => JSON.stringify({ colors })

test('flatten transparent colors on the editor, keep selection alpha and raise faint sidebar accents', async () => {
  const result = await themeColors(
    vsix({
      'light.json': file({
        'editor.background': '#fff',
        'editorWidget.background': '#0008',
        'sideBar.background': '#fff',
        'button.background': '#fefefe',
        ...terminalTokens,
      }),
      'dark.json': file({
        'editor.background': '#000',
        'editor.foreground': '#ffffff80',
        'sideBar.background': '#000',
        'button.background': '#0000',
        ...terminalTokens,
      }),
    }),
    new AbortController().signal,
  )
  expect(result.colors.popover).toBe('#777777')
  expect(result.colors.primary).toBe('#666666')
  expect(result.colors.primaryForeground).toBe('#ffffff')
  expect(result.darkColors.foreground).toBe('#808080')
  expect(result.darkColors.primary).toBe('#999999')
  expect(result.darkColors.primaryForeground).toBe('#161616')
  expect(result.terminal?.cursor).toBe('#ffffff')
  expect(result.darkTerminal?.cursor).toBe('#888888')
  expect(result.darkTerminal?.selectionBackground).toBe('#aabbcc80')
  expect(result.terminal?.brightBlue).toBeUndefined()
})

test('when one variant lacks complete base ANSI colors the other serves both modes', async () => {
  const incomplete = file({
    'editor.background': '#fff',
    ...terminalTokens,
    'terminal.ansiRed': 'url(invalid)',
  })
  const light = await themeColors(vsix({ 'only.json': incomplete }), new AbortController().signal)
  expect(light.terminal).toBeUndefined()
  expect(light.darkTerminal).toBeUndefined()
  const pair = await themeColors(
    vsix({
      'light.json': incomplete,
      'dark.json': file({ 'editor.background': '#000', ...terminalTokens }),
    }),
    new AbortController().signal,
  )
  expect(pair.terminal?.red).toBe('#ff0000')
  expect(pair.terminal).toEqual(pair.darkTerminal)
})

test('a midtone sidebar can need black even when the theme calls itself dark', async () => {
  const result = await themeColors(
    vsix({
      'dark.json': file({
        'editor.background': '#000',
        'sideBar.background': '#777',
        'button.background': '#777',
      }),
    }),
    new AbortController().signal,
  )
  expect(result.darkColors.primary).toBe('#000000')
  expect(result.darkColors.primaryForeground).toBe('#ffffff')
})
