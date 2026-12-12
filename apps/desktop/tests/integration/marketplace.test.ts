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
