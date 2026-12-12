// Only the Marketplace service is synthetic. The Electron download, VSIX reader and preferences are real.
import { appendFileSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const dir = process.env['HERMES_DESKTOP_USER_DATA_DIR']
const localFetch = globalThis.fetch
const source = 'https://paint.gallerycdn.vsassets.io/example.vsix'

globalThis.fetch = async (input, options) => {
  const url = new URL(input.url ?? input)
  if (url.hostname === '127.0.0.1' || url.hostname === 'localhost') return localFetch(input, options)
  if (url.hostname === 'marketplace.visualstudio.com') {
    appendFileSync(join(dir, 'theme-requests'), 'gallery\n')
    if (typeof options?.body === 'string' && options.body.includes('missing'))
      return Response.json({ results: [{ extensions: [] }] })
    return Response.json({
      results: [
        {
          extensions: [
            {
              publisher: { publisherName: 'paint' },
              extensionName: 'sunset',
              displayName: 'Sun\u202eset\u0000',
              versions: [{ files: [{ assetType: 'Microsoft.VisualStudio.Services.VSIXPackage', source }] }],
            },
          ],
        },
      ],
    })
  }
  if (url.href === source) {
    appendFileSync(join(dir, 'downloads'), 'sunset\n')
    return new Response(readFileSync(join(dir, 'sample.vsix')))
  }
  throw new Error('External requests disabled in this test')
}
await import('../../../../dist/main.js')
