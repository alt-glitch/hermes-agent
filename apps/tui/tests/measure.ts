// Every test lays text out as the new UI does: with OpenTUI's measure (`src/ui/measure.ts`).
import { measureWith } from '../src/text/width'
import { rendererMeasure } from '../src/ui/measure'

measureWith(rendererMeasure)
