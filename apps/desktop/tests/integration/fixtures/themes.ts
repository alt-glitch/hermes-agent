import { spawnSync } from 'node:child_process'

/** Independent ZIP writer. No Marketplace, user extension or host filesystem involved. */
const fixture = `
import io,json,sys,zipfile
buf=io.BytesIO()
with zipfile.ZipFile(buf,'w') as archive:
    def put(path,data):
        archive.writestr('extension/'+path,data,compress_type=zipfile.ZIP_DEFLATED)
    files=json.load(sys.stdin)
    entries=[{'path':'./'+path} for path in files]
    archive.writestr('extension/package.json',json.dumps({'contributes':{'themes':entries}}))
    archive.writestr('extension/index.js','throw new Error("No code may run")')
    for path,data in files.items():
        put(path,'x'*data if isinstance(data,int) else data)
sys.stdout.buffer.write(buf.getvalue())
`

export const cssPair = {
  'light.json': `{
    // Strings and comments coexist.
    "name":"https://paint.example/*art*/",
    "type":"light","colors":{"editor.background":"#ffc","button.background":"#0048AA",},
  }`,
  'dark.json': `{"type":"dark",/* variant */"colors":{"editor.background":"#101820","foreground":"#fff","button.background":"url(invalid)"}}`,
}
export const vsix = (files: Record<string, string | number> = cssPair) => {
  const result = spawnSync('python3', ['-I', '-c', fixture], { input: JSON.stringify(files) })
  if (result.status !== 0) throw new Error(result.stderr.toString())
  return result.stdout
}
