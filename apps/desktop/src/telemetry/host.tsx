/** The window's shared-metrics reports, started once the main window mounts (`reports.ts`). */

import { useEffect } from 'react'

import { useServices } from '../app/services'
import { startReports } from './reports'

export const TelemetryHost = () => {
  const services = useServices()
  useEffect(() => startReports(services), [services])
  return null
}
