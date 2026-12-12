import { expect, test } from 'bun:test'
import { PdfPreviews } from '../../main/workspace/pdf.ts'

const data = 'data:application/pdf;base64,'
const source = '%PDF-1.7\nfixture'
const viewer = 'chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/'
const stream = viewer + 'a06e30e2-c84a-4808-ab43-c6deceaa9020'
const open = (pdfs = new PdfPreviews()) => {
  const ticket = pdfs.prepare(1, data + Buffer.from(source).toString('base64'))
  if (!ticket) throw new Error('PDF did not open')
  const { url, name } = ticket
  const top = { name: '', url: 'file:///index.html', parent: null, frameTreeNodeId: 1 }
  const frame = { name, url: 'about:blank', parent: top, frameTreeNodeId: 2 }
  const event = { isMainFrame: false, initiator: top, frame, url }
  const request = new Request(url)
  return { pdfs, top, frame, event, request, url }
}

test('a PDF is a single GET admitted by its exact window, app page and child', async () => {
  const { pdfs, top, frame, event, request, url } = open()
  expect(pdfs.serve(new Request('hermes-media://other/'))).toBeNull()
  expect(pdfs.serve(request)?.status).toBe(404)
  expect(pdfs.allow(2, top, event)).toBe(false)
  expect(pdfs.allow(1, { ...top }, event)).toBe(false)
  expect(pdfs.allow(1, top, { ...event, isMainFrame: true })).toBe(false)
  expect(pdfs.allow(1, top, { ...event, initiator: null })).toBe(false)
  expect(pdfs.allow(1, top, { ...event, initiator: frame })).toBe(false)
  expect(pdfs.allow(1, top, { ...event, frame: { ...frame, name: 'other' } })).toBe(false)
  expect(pdfs.allow(1, top, { ...event, url: url + '?path=index.html' })).toBe(false)
  expect(pdfs.allow(1, top, { ...event, url: 'https://example.invalid/' })).toBe(false)
  expect(pdfs.serve(request)?.status).toBe(404)
  pdfs.release(2, url)
  expect(pdfs.allow(1, top, event)).toBe(true)
  expect(pdfs.allow(1, top, event)).toBe(false)
  expect(pdfs.serve(new Request(url, { method: 'POST' }))?.status).toBe(404)
  const response = pdfs.serve(request)
  expect(response?.headers.get('Content-Type')).toBe('application/pdf')
  expect(response?.headers.get('X-Content-Type-Options')).toBe('nosniff')
  expect(response?.headers.get('Cache-Control')).toBe('no-store')
  expect(await response?.text()).toBe(source)
  expect(pdfs.serve(request)?.status).toBe(404)
})

test('only the embedded Chromium viewer of this exact delivered PDF gets one extension stream', () => {
  const { pdfs, top, frame, event, request, url } = open()
  const child = (parent = { ...frame, url }, origin = viewer + 'index.html', target = stream) => {
    const initiator = { parent, name: '', url: origin, frameTreeNodeId: 3 }
    return {
      initiator,
      isMainFrame: false,
      url: target,
      frame: { parent: initiator, url: 'about:blank', name: '', frameTreeNodeId: 4 },
    }
  }
  expect(pdfs.allow(1, top, event)).toBe(true)
  expect(pdfs.allow(1, top, child())).toBe(false)
  expect(pdfs.serve(request)?.status).toBe(200)
  expect(pdfs.allow(1, top, child({ ...frame, url, frameTreeNodeId: 5 }))).toBe(false)
  expect(pdfs.allow(1, top, child({ ...frame, url, name: 'other' }))).toBe(false)
  expect(pdfs.allow(1, top, child(frame))).toBe(false)
  expect(pdfs.allow(1, top, child(undefined, 'about:srcdoc'))).toBe(false)
  expect(pdfs.allow(1, top, child(undefined, undefined, 'file:///index.html'))).toBe(false)
  expect(pdfs.allow(1, top, child(undefined, undefined, viewer + 'index.html'))).toBe(false)
  expect(pdfs.allow(1, top, child())).toBe(true)
  expect(pdfs.allow(1, top, child())).toBe(false)
})

test('closing, navigating, releasing or switching connections cancels an in-flight PDF', () => {
  const { pdfs, top, event, url, request } = open()
  const second = open(pdfs)
  expect(pdfs.allow(1, top, event)).toBe(true)
  pdfs.release(1, url)
  expect(pdfs.serve(request)?.status).toBe(404)
  pdfs.forget(2)
  expect(pdfs.allow(1, second.top, second.event)).toBe(true)
  pdfs.forget(1)
  expect(pdfs.serve(second.request)?.status).toBe(404)
  const third = open(pdfs)
  pdfs.generation(1)
  expect(pdfs.allow(1, third.top, third.event)).toBe(false)
  expect(pdfs.serve(third.request)?.status).toBe(404)
})

test('PDF inputs enforce exact type, base64, header and size', () => {
  const pdfs = new PdfPreviews()
  const bytes = Buffer.alloc(16 * 1024 * 1024 + 1)
  bytes.write(source)
  expect(pdfs.prepare(1, data + bytes.toString('base64'))).toBeNull()
  expect(pdfs.prepare(1, 'data:text/html;base64,JVBERi0=')).toBeNull()
  expect(pdfs.prepare(1, data + 'JVBERi0=extra')).toBeNull()
  expect(pdfs.prepare(1, data + 'PGh0bWw+')).toBeNull()
})
