import { saveExport } from './files.ts'
import { imageExtension } from './media.ts'

const MAX_BYTES = 25 << 20

// Signed download URLs often end in a bare hash. Suggest a single filename
// with the response's image extension. Never put the query into a filename.
function imageName(url: URL, extension: string): string {
  let name = ''
  try {
    name = decodeURIComponent(url.pathname.split('/').at(-1) ?? '')
      .replace(/\.[^.]*$/, '')
      .replace(/[^\p{L}\p{N} _-]+/gu, '-')
      .slice(0, 72)
      .trim()
  } catch {
    // Malformed escapes are not usable in the suggested filename.
  }
  if (!name || /^(?:con|aux|nul|prn|com\d|lpt\d)$/i.test(name)) name = 'image'
  return name + extension
}

/** Only an explicit Download uses this path. No Chromium session, credentials,
 * gateway headers or redirects. The OS dialog chooses the sole write target. */
export async function saveWebImage(
  raw: string,
  choose: (suggested: string) => Promise<string | null>,
  request: (url: URL, options: RequestInit) => Promise<Response> = fetch,
): Promise<boolean> {
  const url = URL.parse(raw)
  if (!url || !/^https?:\/\//i.test(raw) || url.username || url.password)
    throw new Error('An HTTP(S) image URL without credentials is required.')
  const response = await request(url, {
    credentials: 'omit',
    redirect: 'error',
    signal: AbortSignal.timeout(30_000),
  })
  const type = response.headers.get('content-type')?.split(';')[0]?.trim().toLowerCase()
  const ext = type && imageExtension(type)
  if (response.status !== 200 || !ext || !response.body) {
    await response.body?.cancel()
    throw new Error('The server did not return a supported image.')
  }
  const chunks: Uint8Array[] = []
  let length = 0
  for await (const chunk of response.body) {
    if (!(chunk instanceof Uint8Array)) throw new Error('Invalid image response.')
    length += chunk.byteLength
    if (length > MAX_BYTES) throw new Error('The image exceeds 25 MiB.')
    chunks.push(chunk)
  }
  if (!length) throw new Error('The image is empty.')
  const path = await choose(imageName(url, ext))
  if (!path) return false
  await saveExport(path, file => file.writeFile(Buffer.concat(chunks, length)))
  return true
}
