import { stacks, withUi } from './stacks'
import { closeCores } from './cores'
const [name = 'xterm', envJson = '{}'] = process.argv.slice(2)
const stack = stacks().find(s => s.name === name)
if (stack === undefined) throw new Error('no stack')
await withUi(stack, JSON.parse(envJson), async ui => {
  await ui.type('\x1b[<35;4', 700, '\x00', 'ok')
  console.log(name, 'composer', JSON.stringify(await ui.composer()), JSON.stringify(await ui.submit()))
})
closeCores()
