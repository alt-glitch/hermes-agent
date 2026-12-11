import { stacks, withUi } from './stacks'
import { closeCores } from './cores'
const [name = 'xterm'] = process.argv.slice(2)
const stack = stacks().find(s => s.name === name)
if (stack === undefined) throw new Error('no stack')
await withUi(stack, {}, async ui => {
  await ui.type('abc', '\x03', '\x03')
  console.log('exit', JSON.stringify(await ui.exited()))
  const out = await ui.output()
  console.log('modes', JSON.stringify(out.match(/\x1b\[\?[0-9;]+[hl]/g)))
})
closeCores()
