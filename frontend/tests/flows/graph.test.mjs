import assert from 'node:assert/strict'
import test from 'node:test'
import {
  append,
  arrange,
  bounds,
  buildDataset,
  columns,
  connect,
  copyPipeline,
  inputNames,
  mayLink,
  NEW_PORT,
  nodeView,
  outputNames,
  removeNode,
  renamePort,
  linkKey,
  curve,
  wirePath,
  displayVersion,
} from '../../src/modules/flows/graph.ts'
import { parameterIssue, repairParameter } from '../../src/modules/flows/draftParameters.ts'
import { historyOnly, runOptions } from '../../src/modules/flows/options.ts'
import { inputSeconds, local } from '../../src/shared/format.ts'

function setup() {
  const nodes = []
  const node = (op, id, signal) => append(nodes, { op, signal: id }, { x: 40, y: 20 }, signal)
  const source = (n, port = 'value') => ({ node: n.id, port })
  return { nodes, node, source }
}
test('画布显式多端口，计算节点不把预览与写入当作上游输出', () => {
  const { nodes, node, source } = setup()
  const model = {
    id: 'spots',
    version: '1',
    name: '光斑提取',
    inputs: { ccd: {}, coordinates: {} },
    outputs: { centers: {}, power: {} },
  }
  const calc = append(nodes, { op: 'model', model }, { x: 10, y: 20 })
  const sink = node('write')
  assert.deepEqual(inputNames(calc, [model]), ['ccd', 'coordinates'])
  assert.deepEqual(outputNames(calc, [model]), ['centers', 'power'])
  assert.deepEqual(outputNames(sink, [model]), [])
  assert.deepEqual(outputNames(node('preview'), [model]), [])
  connect(nodes, sink, 'x', source(calc, 'power'))
  assert.equal(linkKey(sink.inputs.x), 'spots.power')
  assert.equal(nodeView(calc, [model]).height, 108)
  removeNode(nodes, calc.id)
  assert.deepEqual(sink.inputs, {})
})
test('画布拦截自环和间接环，断开后可重新连接', () => {
  const { nodes, node, source } = setup(),
    a = node('filter'),
    b = node('formula'),
    c = node('convert')
  connect(nodes, b, 'a', source(a))
  connect(nodes, c, 'x', source(b))
  assert.equal(mayLink(nodes, c.id, a.id), false)
  assert.throws(() => connect(nodes, a, 'x', source(c)), /循环/)
  assert.throws(() => connect(nodes, b, 'a', source(b)), /循环/)
  assert.deepEqual(b.inputs.a, source(a))
  connect(nodes, b, 'a')
  assert.equal(mayLink(nodes, c.id, a.id), true)
  connect(nodes, a, 'x', source(c))
  assert.deepEqual(a.inputs.x, source(c))
})
test('端口重命名、列排序、删除和重复测点标识保持一致', () => {
  const { nodes, node, source } = setup()
  const x = node('signal', 'abc'),
    y = node('signal', 'abc'),
    f = node('formula'),
    data = node('dataset')
  assert.equal(x.id, 'abc')
  assert.equal(y.id, 'abc_2')
  connect(nodes, f, 'a', source(x))
  connect(nodes, f, 'b', source(y))
  renamePort(f, 'a', 'alpha')
  assert.equal(f.params.expression, 'alpha + b')
  assert.deepEqual(inputNames(f, []), ['alpha', 'b', NEW_PORT])
  connect(nodes, data, NEW_PORT, source(f))
  connect(nodes, data, NEW_PORT, source(f))
  assert.deepEqual(columns(data), ['formula', 'formula_2'])
  data.params.columns.reverse()
  renamePort(data, 'formula_2', 'delta')
  assert.deepEqual(data.params.columns, ['delta', 'formula'])
  assert.throws(() => renamePort(data, 'delta', 'timestamp'), /保留/)
  assert.throws(() => renamePort(data, 'delta', 'formula'), /使用/)
  assert.throws(() => renamePort(data, 'delta', '__proto__'), /字母/)
  assert.throws(() => node('dataset'), /一个/)
  removeNode(nodes, f.id)
  assert.deepEqual(data.params.columns, [])
  assert.deepEqual(data.inputs, {})
})
test('归档生成特征排除仿真真值、波形与已删除的测点，标签不得进入公式', () => {
  const pipe = { nodes: [] },
    signals = {
      ccd: { origin: 'instrument', value_type: 'array' },
      drift: { origin: 'truth', value_type: 'number' },
      bad: { origin: 'manual', value_type: 'waveform' },
      temp: { origin: 'instrument', value_type: 'number' },
    }
  const capture = { kind: 'fast_loop', signals: { ...signals, temp: { origin: 'truth' } } }
  buildDataset(pipe, signals, ['ccd', 'temp', 'drift', 'bad', 'missing'], capture)
  assert.equal(pipe.nodes.length, 2)
  const [out, ccd] = pipe.nodes
  assert.equal(ccd.params.capture_kind, 'fast_loop')
  assert.equal(ccd.params.same_capture, true)
  assert.deepEqual(out.params.columns, ['ccd'])
  const label = append(
    pipe.nodes,
    { op: 'signal', signal: 'drift' },
    { x: 40, y: 100 },
    signals.drift,
  )
  const f = append(pipe.nodes, { op: 'formula' }, { x: 300, y: 100 })
  assert.equal(label.params.role, 'label')
  assert.throws(() => connect(pipe.nodes, f, 'a', { node: label.id, port: 'value' }), /训练标签/)
  connect(pipe.nodes, out, NEW_PORT, { node: label.id, port: 'value' })
  assert.deepEqual(out.params.columns, ['ccd', 'drift'])
})
test('归档取消同批和普通历史训练不会隐式启用同批，另存保留本地字段且丢弃服务端发布状态', () => {
  const source = { a: { value_type: 'number' } }
  const selected = [{ id: 'a', column: 'x', name: 'A', role: 'feature', sameCapture: false }]
  const capture = { kind: 'fast', signals: source }
  const pipe = {
    id: 'old',
    name: '原稿',
    version: 3,
    published_version: 1,
    enabled: true,
    nodes: [],
    description: '',
    trigger: { kind: 'manual' },
  }
  buildDataset(pipe, source, ['a'], capture, selected)
  assert.equal(pipe.nodes[1].params.same_capture, false)
  const copy = copyPipeline(pipe, 'new')
  assert.equal(copy.id, 'new')
  assert.equal(copy.version, 0)
  assert.equal(copy.enabled, undefined)
  assert.equal(copy.published_version, undefined)
  assert.deepEqual(copy.nodes, pipe.nodes)
  copy.nodes[1].params.same_capture = true
  assert.equal(pipe.nodes[1].params.same_capture, false)
  const ordinary = { nodes: [] }
  buildDataset(ordinary, source, ['a'])
  assert.equal(ordinary.nodes[1].params.same_capture, undefined)
})
test('异常草稿仍能浏览、连线和定点修复，加载不会改写原参数', () => {
  const { node, source } = setup()
  const a = node('signal', 'a')
  a.params.node_id = ' a '
  const f = node('formula')
  f.params = { expression: 12, unit: 'W' }
  f.inputs = { a: source(a) }
  const sink = node('dataset')
  sink.params.columns = 99
  sink.inputs = { result: source(f) }
  assert.deepEqual(inputNames(f, []), ['a', NEW_PORT])
  assert.deepEqual(inputNames(sink, []), ['result', NEW_PORT])
  assert.equal(f.params.expression, 12)
  assert.equal(sink.params.columns, 99)
  renamePort(f, 'a', 'b')
  for (const n of [a, f, sink]) {
    const issue = parameterIssue(n)
    assert.ok(issue)
    repairParameter(n, issue.key)
    assert.equal(parameterIssue(n), undefined)
  }
  assert.equal(a.params.node_id, 'a')
  assert.deepEqual(f.params, { expression: '12', unit: 'W' })
  assert.deepEqual(sink.params.columns, ['result'])
  for (const [op, field, bad] of [
    ['constant', 'data_spec', { dtype: 'float64', shape: 'bad' }],
    ['constant', 'value', [1, 2]],
    ['index', 'indices', '3'],
    ['dataset', 'columns', [null, []]],
    ['write', 'node_id', { toString: 1 }],
  ]) {
    const item = { op, params: { [field]: bad }, inputs: {} }
    assert.equal(parameterIssue(item).key, field)
    assert.doesNotThrow(() => nodeView(item, []))
    repairParameter(item, field)
    assert.equal(parameterIssue(item), undefined)
  }
})
test('自动布局按依赖排序，含环的未完成草稿也能安全排布', () => {
  const { nodes, node, source } = setup()
  const f = node('formula'),
    a = node('signal', 'a'),
    b = node('signal', 'b'),
    out = node('dataset')
  connect(nodes, f, 'a', source(a))
  connect(nodes, f, 'b', source(b))
  connect(nodes, out, NEW_PORT, source(f))
  arrange(nodes, [])
  assert.ok(a.x < f.x && b.x === a.x && f.x < out.x)
  assert.ok(a.y + nodeView(a, []).height < b.y)
  assert.ok(bounds(nodes.map((n) => nodeView(n, []))).width > 600)
  a.inputs.x = source(f)
  assert.doesNotThrow(() => arrange(nodes, []))
})
test('跨层连线绕开中间节点，无遮挡时保留直达曲线', () => {
  const { node } = setup(),
    convert = node('convert')
  convert.x = 242
  const from = { x: 180, y: 70 },
    to = { x: 484, y: 70 }
  const view = nodeView(convert, [])
  assert.ok(wirePath(from, to, [view]).includes(' H'))
  convert.y = 175
  assert.equal(wirePath(from, to, [view]), curve(from, to))
  assert.equal(displayVersion('v1-optics'), 'v1-optics')
  assert.equal(displayVersion('1.0.2'), 'v1.0.2')
})
const form = {
  mode: 'history',
  session: 'session_1',
  capture: 'capture_2',
  range: false,
  start: '2026-12-24T00:00:00+08:00',
  end: '2026-12-24T00:00:01+08:00',
  align: 'union',
  step: 0.5,
  fill: 'none',
  maxAge: 0,
  missing: 'keep',
}
test('会话、时间区间、固定间隔、基准测点与前向填充按需提交', () => {
  const { nodes, node } = setup()
  const input = node('signal', 'camera')
  node('signal', 'truth', { origin: 'truth' })
  assert.ok(historyOnly(nodes))
  assert.deepEqual(runOptions(form, nodes), {
    mode: 'history',
    session_id: 'session_1',
    fill: 'none',
    missing: 'keep',
  })
  const res = runOptions({ ...form, session: '', align: 'step' }, nodes, 4)
  assert.equal(res.step_s, 0.5)
  assert.equal(res.end - res.start, 1)
  assert.equal(res.version, 4)
  assert.equal(res.capture_id, undefined)
  assert.throws(() => runOptions({ ...form, align: 'anchor', anchor: 'truth' }, nodes), /基准/)
  assert.throws(() => runOptions({ ...form, fill: 'forward' }, nodes), /期限/)
  assert.throws(() => runOptions({ ...form, session: '', end: form.start }, nodes), /结束时间/)
  const replay = runOptions(
    { ...form, mode: 'replay', align: 'anchor', anchor: input.id, fill: 'forward', maxAge: 4 },
    nodes,
  )
  assert.deepEqual(replay, {
    mode: 'replay',
    anchor: 'camera',
    fill: 'forward',
    max_age_s: 4,
    session_id: 'session_1',
    missing: 'keep',
  })
})
test('历史分析进入训练集后，未编辑的边界保留亚毫秒精度，修改后使用新值', () => {
  const initial = { mode: 'history', start: 1766562000.123456, end: 1766562000.123789 }
  const input = { ...form, session: '', start: local(initial.start), end: local(initial.end) }
  assert.match(input.start, /\.123$/)
  const opts = runOptions(input, [], undefined, initial)
  assert.equal(opts.start, initial.start)
  assert.equal(opts.end, initial.end)
  const changed = runOptions({ ...input, end: local(1766562000.456) }, [], undefined, initial)
  assert.equal(changed.end, 1766562000.456)
  assert.equal(inputSeconds(local(0), 0), 0)
})
test('实时选项排除历史参数，数据集和训练标签不可实时运行', () => {
  const { nodes, node } = setup()
  node('signal', 'power')
  const opts = runOptions(
    { ...form, mode: 'live', range: true, align: 'step', fill: 'forward', maxAge: 5 },
    nodes,
    2,
  )
  assert.deepEqual(opts, {
    mode: 'live',
    session_id: 'session_1',
    capture_id: 'capture_2',
    version: 2,
  })
  node('dataset')
  assert.throws(() => runOptions({ ...form, mode: 'live' }, nodes), /历史/)
})
