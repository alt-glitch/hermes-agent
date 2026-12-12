import { AppWindow, until } from './world'

export const pdfSample = () => {
  const stream = 'BT /F1 24 Tf 40 160 Td (Hermes PDF fixture) Tj ET\n'
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 320] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length ' + stream.length + ' >>\nstream\n' + stream + 'endstream',
  ]
  let doc = '%PDF-1.4\n'
  let table = 'xref\n0 6\n0000000000 65535 f \n'
  for (const [i, object] of objects.entries()) {
    table += String(doc.length).padStart(10, '0') + ' 00000 n \n'
    doc += i + 1 + ' 0 obj\n' + object + '\nendobj\n'
  }
  return doc + table + 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + doc.length + '\n%%EOF\n'
}

/** Chromium embeds a second, plugin-hosted frame with the same URL. A
 * blank iframe or the viewer toolbar alone do not constitute a preview. */
export async function nativePdf(app: AppWindow) {
  const frame = "document.querySelector('iframe.workspace-pdf')"
  await app.waitFor(frame + "?.src.startsWith('hermes-media://pdf/')", 'authorized PDF preview', 6000)
  const url = await app.eval<string>(frame + '.src')
  await until(
    async () =>
      (await AppWindow.targets(app.port)).filter(target => target.type === 'iframe' && target.url === url)
        .length === 2
        ? true
        : null,
    8000,
    'native PDF viewer',
  )
  return url
}
