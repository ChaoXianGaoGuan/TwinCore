import type { ArrayResource, DataSpec, Reading, Signal } from '../../shared/model'

export interface Page<T> {
  items: T[]
  total: number
}
export interface Session {
  session_id: string
  name: string
  description: string
  source_id: string
  subject_id?: string | null
  started_at: number
  ended_at: number | null
  status: 'active' | 'completed' | 'interrupted'
  context: Record<string, unknown>
  capture_count: number
}
export interface Batch {
  capture_id: string
  session_id?: string | null
  source_id: string
  started_at: number
  ended_at: number
  status: string
  kind: string
  context: Record<string, unknown>
  sample_count: number
}
export interface Capture extends Batch {
  samples: Record<string, Reading>
  signals: Record<string, Pick<Signal, 'origin' | 'data_spec'> & { name: string }>
}
export interface TrainingExample {
  dataset_id: string
  capture_id: string
  image: ArrayResource
  model_id: string
  version: string
  run_id: string
  pipeline_id: string
  train_rows: number
  estimated: number
  online_estimate: number
  held_out_label: number
}
export interface Demo {
  training_example?: TrainingExample | null
  enabled: boolean
  presets: Record<string, string>
  preset: string
  active: boolean
  session_id: string
  source_id: string
  array: string
  preset_name: string
  latest_capture_id?: string
  latest_fast_id?: string | null
  t_s: number
  action_count: number
  max_actions: number
}

export type Ports = Record<string, DataSpec>
export interface Algorithm {
  id: string
  name: string
  description: string
  version: string
  endpoint: string
  inputs: Ports
  outputs: Ports
  timeout_s: number
}
export interface Algorithms {
  items: Algorithm[]
  simulation: boolean
  optical_demo: boolean
  allowed_ports: number[]
}
export type Op =
  | 'signal'
  | 'constant'
  | 'property'
  | 'convert'
  | 'filter'
  | 'formula'
  | 'stats'
  | 'index'
  | 'window'
  | 'model'
  | 'write'
  | 'dataset'
  | 'action'
  | 'preview'
export interface Link {
  node: string
  port: string
}
export interface NodeParams {
  node_id?: string
  data_spec?: DataSpec | null
  independent?: boolean
  same_capture?: boolean
  aggregation?: string
  max_age_s?: number
  role?: 'feature' | 'label'
  capture_kind?: string
  value?: string | number | boolean
  unit?: string
  property_id?: string
  min?: number
  max?: number
  expression?: string
  method?: string
  indices?: number[]
  size?: number
  model_id?: string
  version?: string
  name?: string
  columns?: string[]
  operation?: string
  mode?: 'review' | 'automatic'
}
export interface FlowNode {
  id: string
  name: string
  op: Op
  params: NodeParams
  inputs: Record<string, Link>
  x: number
  y: number
}
export interface Trigger {
  kind: 'manual' | 'interval' | 'capture'
  seconds?: number
  source_id?: string
  capture_kind?: string
}
export interface Pipeline {
  id: string
  name: string
  description: string
  nodes: FlowNode[]
  trigger: Trigger
  version: number
  published_version?: number | null
  published_trigger?: Trigger | null
  archived?: boolean
  enabled?: boolean
  updated_at?: number
}
export interface Validation {
  valid: boolean
  warnings?: string[]
  order: string[]
  ports: Record<string, Ports>
}
export interface Options {
  mode: 'live' | 'history' | 'replay'
  version?: number
  session_id?: string
  capture_id?: string
  start?: number
  end?: number
  step_s?: number
  anchor?: string
  fill?: 'none' | 'forward'
  max_age_s?: number
  missing?: 'keep' | 'drop' | 'fail'
}
export interface Quality {
  total: number
  missing: number
  filled: number
  invalid: number
}
export interface Operation {
  id: string
  run_id: string
  operation: string
  parameters: Record<string, unknown>
  status: 'simulated' | 'pending' | 'executing' | 'applied' | 'rejected' | 'failed' | 'unknown'
  created_at: number
  expires_at?: number | null
  context?: { session_id?: string; capture_id?: string }
  result?: {
    verification?: {
      capture_id?: string
      valid?: boolean
      readback_matches?: boolean
      [key: string]: unknown
    }
    readback?: Record<string, unknown>
    [field: string]: unknown
  } | null
  error?: string | null
}
export interface Summary {
  id: string
  pipeline_id: string
  pipeline_name: string
  version: number
  mode: Options['mode']
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted'
  created_at: number
  started_at?: number | null
  finished_at?: number | null
  row_count: number
  dataset_id?: string | null
  error?: string | null
  trigger: string
}
export interface Preview {
  columns: string[]
  rows: unknown[][]
  quality: Record<string, Quality>
  row_count: number
}
export interface Run extends Summary, Preview {
  server_time?: number
  options: Options
  trace?: {
    published?: Record<string, Reading>
    capture_id?: string
    session_id?: string
    [key: string]: unknown
  }
  outputs: Record<string, Record<string, unknown>>
  actions: Operation[]
  logs: string[]
}
export interface Dataset {
  id: string
  name: string
  run_id: string
  pipeline_id: string
  version: number
  created_at: number
  row_count: number
  columns: string[]
  has_arrays: boolean
  size_bytes: number
}
export interface DatasetDetail extends Dataset, Preview {
  manifest: {
    pipeline?: Pipeline
    warnings?: string[]
    features: string[]
    labels: string[]
    field_specs: Ports
    [key: string]: unknown
  }
}
export interface Derivation {
  pipeline: Pipeline
  warnings: string[]
}
