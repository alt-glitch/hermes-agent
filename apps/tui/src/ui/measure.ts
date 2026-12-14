/**
 * OpenTUI's own measure of one grapheme cluster under a width method: what the new UI lays text out with, so
 * a row is as wide on screen as it was laid out (`text/width.ts`). Its tests and the gallery use it too.
 */

import { measureEditText } from '@opentui/core'
import type { Measure } from '../text/width'

export const rendererMeasure: Measure = (cluster, method) => measureEditText(cluster, { widthMethod: method })
