import {
  Activity,
  Axis3D,
  Braces,
  Calculator,
  Cpu,
  Database,
  Eye,
  Filter,
  Gauge,
  ListOrdered,
  Radio,
  Sigma,
  SquareEqual,
  Timer,
} from 'lucide-vue-next'
import type { Op } from './types'

export const icons: Record<Op, typeof Cpu> = {
  signal: Activity,
  property: Braces,
  constant: SquareEqual,
  convert: ListOrdered,
  filter: Filter,
  formula: Calculator,
  stats: Sigma,
  index: Axis3D,
  window: Timer,
  model: Cpu,
  dataset: Database,
  preview: Eye,
  write: Radio,
  action: Gauge,
}
