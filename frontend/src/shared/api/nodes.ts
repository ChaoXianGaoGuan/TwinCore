import type { Entity, NumberDisplay, Signal, Snapshot } from '../model'

type Endpoint = '' | 'property' | 'relations' | 'delete-preview' | 'history' | 'history/range'

// 含斜线的旧标识会被路由再解码，点段会被浏览器折叠。用查询参数保留原始身份。
export function nodePath(id: string, endpoint: Endpoint = '', query = new URLSearchParams()) {
  let path = endpoint.startsWith('history') ? 'signals' : 'nodes'
  const params = new URLSearchParams(query)
  if (id === '.' || id === '..' || /[/\\?#%\p{Cc}]/u.test(id)) params.set('key', id)
  else path += '/' + encodeURIComponent(id)
  if (endpoint) path += '/' + endpoint
  return path + (params.size ? '?' + params : '')
}

type ModelVersion = Pick<Snapshot, 'model_id' | 'structure_revision'>

export function versionedPath(path: string, base: ModelVersion) {
  const query = new URLSearchParams({
    model_id: base.model_id,
    revision: String(base.structure_revision),
  })
  return path + '?' + query
}

export interface DeletePreview extends ModelVersion {
  points: string[]
  shared: string[]
  ids: string[]
  relations: string[]
}

// 将已核对的预览和最终删除请求绑定，避免提交时套用新快照或另一组选项。
export function deletionPath(
  base: ModelVersion,
  preview: ModelVersion,
  id: string,
  points: URLSearchParams,
) {
  if (preview.model_id !== base.model_id || preview.structure_revision !== base.structure_revision)
    throw Error('删除预览与打开时的模型或版本不一致，请关闭面板后重新预览。')
  const query = new URLSearchParams(points)
  query.set('model_id', preview.model_id)
  query.set('revision', String(preview.structure_revision))
  return nodePath(id, '', query)
}

interface NodeEdits {
  name?: string
  group_id?: string | null
  properties?: Record<string, unknown>
  connection?: boolean
  signal?: false | Record<string, unknown>
  display?: NumberDisplay
  history?: { mode: Signal['history']['mode']; interval_seconds?: number }
}

// 属性字典由服务端整体替换。比较时忽略键顺序，清空最后一个属性时仍要发送空字典。
export function nodePatch(base: Snapshot, node: Entity, draft: NodeEdits) {
  const changed = { ...draft }
  const id = node.node_id
  const signal = base.signals[id]
  if (draft.name === node.name) delete changed.name
  if (draft.group_id === node.group_id) delete changed.group_id
  if (draft.connection === Object.hasOwn(base.connections, id)) delete changed.connection
  if (draft.properties) {
    const old = base.property_values[id] ?? {}
    const fields = Object.entries(draft.properties)
    if (fields.length === Object.keys(old).length && fields.every(([k, v]) => old[k] === v))
      delete changed.properties
  }
  if (signal && draft.display) {
    const old = signal.display ?? { mode: 'auto' }
    if (old.mode === draft.display.mode && (old.digits ?? null) === (draft.display.digits ?? null))
      delete changed.display
  }
  if (signal && draft.history) {
    const old = signal.history
    if (
      old.mode === draft.history.mode &&
      (old.interval_seconds ?? null) === (draft.history.interval_seconds ?? null)
    )
      delete changed.history
  }
  if (!Object.keys(changed).length) return
  return { ...changed, model_id: base.model_id, revision: base.structure_revision }
}
