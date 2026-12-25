<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { Maximize, Minus, Plus, Network, Workflow, Trash2, X } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { specLabel, unitLabel, valueUnit } from '../../../shared/dataSpec'
import type { Algorithm, FlowNode, Link, Validation } from '../types'
import {
  anchor,
  bounds,
  color,
  curve,
  displayVersion,
  labelOf,
  NEW_PORT,
  NODE_WIDTH,
  nodeView,
  operations,
  PORT_SPACING,
  PORT_TOP,
  wirePath,
  type Position,
  type View,
} from '../graph'
import { icons } from '../icons'
import { parameterIssue } from '../draftParameters'

const props = defineProps<{
  nodes: FlowNode[]
  selected?: string
  models: Algorithm[]
  validation?: Validation
  readonly?: boolean
}>()
const emit = defineEmits<{
  select: [id?: string]
  drop: [at: Position]
  move: [id: string, at: Position]
  arrange: []
  connect: [id: string, port: string, link?: Link]
  remove: [id: string]
  insert: []
}>()
const twin = useTwin()
const surface = ref<HTMLDivElement>()
const zoom = ref(1)
const offset = ref<Position>({ x: 0, y: 0 })
const wire = ref<Link>()
const startPoint = ref<Position>()
const wireTip = ref<Position>()
const moving = ref<{ id: string; point: Position }>()
const table = computed(() =>
  props.nodes.map((node) => {
    const n = moving.value?.id === node.id ? { ...node, ...moving.value.point } : node
    return nodeView(n, props.models)
  }),
)
const mapped = computed(() => new Map(table.value.map((view) => [view.n.id, view])))
const paths = computed(() =>
  table.value.flatMap((to) =>
    Object.entries(to.n.inputs).flatMap(([port, link]) => {
      const source = mapped.value.get(link.node)
      if (!source) return []
      return [
        {
          to: to.n.id,
          port,
          from: source.n.id,
          d: wirePath(anchor(source, link.port), anchor(to, port, true), table.value),
          highlight: props.selected === source.n.id || props.selected === to.n.id,
        },
      ]
    }),
  ),
)
const line = computed(() => {
  if (!wire.value || !wireTip.value) return ''
  const view = mapped.value.get(wire.value.node)
  return view ? curve(anchor(view, wire.value.port), wireTip.value) : ''
})
const hint = computed(() =>
  wire.value
    ? '选择左侧输入端口 · Esc 取消'
    : props.readonly
      ? '历史版本 · 只读'
      : props.nodes.length
        ? '拖动节点排布，连接右侧输出与左侧输入'
        : '',
)
const overview = computed(() => ({
  backgroundSize: Math.max(12, 20 * zoom.value) + 'px ' + Math.max(12, 20 * zoom.value) + 'px',
  backgroundPosition: offset.value.x + 'px ' + offset.value.y + 'px',
}))
const transform = computed(() => ({
  transform:
    'translate(' + offset.value.x + 'px,' + offset.value.y + 'px) scale(' + zoom.value + ')',
}))
function point(x: number, y: number) {
  const box = surface.value!.getBoundingClientRect()
  return {
    x: (x - box.left - offset.value.x) / zoom.value,
    y: (y - box.top - offset.value.y) / zoom.value,
  }
}
function clamp(scale: number) {
  return Math.max(0.14, Math.min(2, scale))
}
function fit() {
  if (!surface.value) return
  const { clientWidth: w, clientHeight: h } = surface.value
  const box = bounds(table.value)
  zoom.value = clamp(Math.min(1, (w - 60) / box.width, (h - 108) / box.height))
  offset.value = {
    x: (w - box.width * zoom.value) / 2 - box.x * zoom.value,
    y: (h - box.height * zoom.value) / 2 - box.y * zoom.value - 6,
  }
}
function changeZoom(factor: number, ev?: WheelEvent) {
  if (!surface.value) return
  const b = surface.value.getBoundingClientRect()
  const mid = point(ev?.clientX ?? b.x + b.width / 2, ev?.clientY ?? b.y + b.height / 2)
  const prior = zoom.value
  zoom.value = clamp(zoom.value * factor)
  offset.value.x += mid.x * (prior - zoom.value)
  offset.value.y += mid.y * (prior - zoom.value)
}
function reveal(id: string) {
  const node = mapped.value.get(id)
  if (!node || !surface.value) return
  const { clientWidth: w, clientHeight: h } = surface.value
  const x = node.n.x * zoom.value + offset.value.x,
    y = node.n.y * zoom.value + offset.value.y
  if (
    x < 20 ||
    x + NODE_WIDTH * zoom.value > w - 20 ||
    y < 20 ||
    y + node.height * zoom.value > h - 50
  ) {
    offset.value = {
      x: w / 2 - (node.n.x + NODE_WIDTH / 2) * zoom.value,
      y: Math.max(20, (h - node.height * zoom.value) / 2) - node.n.y * zoom.value,
    }
  }
}
function insertionPoint() {
  if (!surface.value) return { x: 32, y: 32 }
  const b = surface.value.getBoundingClientRect()
  const p = point(b.x + b.width / 2, b.y + b.height / 2)
  return { x: Math.round(p.x - NODE_WIDTH / 2), y: Math.round(p.y - 42) }
}
defineExpose({ fit, reveal, insertionPoint })
let observer: ResizeObserver
onMounted(() => {
  observer = new ResizeObserver(fit)
  observer.observe(surface.value!)
  fit()
})
onBeforeUnmount(() => observer?.disconnect())
watch(() => props.readonly, cancel)
watch(
  () => props.nodes.length,
  () => {
    if (wire.value && !mapped.value.has(wire.value.node)) cancel()
  },
)

type Gesture = { id: number; kind: 'pan' | 'move' | 'wire'; origin: Position; node?: string }
let drag: Gesture | undefined
function cancel() {
  if (drag && surface.value?.hasPointerCapture(drag.id))
    surface.value.releasePointerCapture(drag.id)
  drag = undefined
  wire.value = undefined
  wireTip.value = undefined
  startPoint.value = undefined
  moving.value = undefined
}
function begin(ev: PointerEvent, kind: Gesture['kind'], node?: FlowNode, port?: string) {
  if (ev.button !== 0 || !ev.isPrimary || !surface.value) return
  ev.preventDefault()
  cancel()
  surface.value.focus({ preventScroll: true })
  if (props.readonly && kind !== 'pan') {
    emit('select', node?.id)
    return
  }
  drag = { id: ev.pointerId, kind, origin: { ...(node ?? offset.value) }, node: node?.id }
  startPoint.value = { x: ev.clientX, y: ev.clientY }
  surface.value.setPointerCapture(ev.pointerId)
  if (kind === 'wire' && node && port) wire.value = { node: node.id, port }
}
function motion(ev: PointerEvent) {
  if (wire.value) wireTip.value = point(ev.clientX, ev.clientY)
  if (!drag || drag.id !== ev.pointerId || !startPoint.value) return
  const dx = ev.clientX - startPoint.value.x,
    dy = ev.clientY - startPoint.value.y
  if (Math.abs(dx) + Math.abs(dy) < 3) return
  const { origin } = drag
  if (drag.kind === 'pan') offset.value = { x: origin.x + dx, y: origin.y + dy }
  if (drag.kind === 'move' && drag.node)
    moving.value = {
      id: drag.node,
      point: {
        x: Math.round(origin.x + dx / zoom.value),
        y: Math.round(origin.y + dy / zoom.value),
      },
    }
}
function finish(ev: PointerEvent) {
  if (!drag || ev.pointerId !== drag.id) return
  const { kind, node, origin } = drag
  const link = wire.value,
    placement = moving.value
  cancel()
  if (kind === 'wire' && link) {
    const input = document
      .elementFromPoint(ev.clientX, ev.clientY)
      ?.closest<HTMLElement>('[data-inlet]')
    const { inlet, pin } = input?.dataset ?? {}
    if (inlet && pin) emit('connect', inlet, pin, link)
    else wire.value = link
  } else if (kind === 'move' && node) {
    if (placement) emit('move', node, placement.point)
    else emit('select', node)
  } else if (kind === 'pan' && origin.x === offset.value.x && origin.y === offset.value.y)
    emit('select')
}
function inlet(n: FlowNode, port: string) {
  if (wire.value && !props.readonly) {
    emit('connect', n.id, port, wire.value)
    cancel()
  } else emit('select', n.id)
}
function drop(ev: DragEvent) {
  if (props.readonly || !ev.dataTransfer?.types.includes('application/x-twincore-node')) return
  const p = point(ev.clientX, ev.clientY)
  emit('drop', { x: Math.round(p.x - NODE_WIDTH / 2), y: Math.round(p.y - 35) })
}
function keydown(ev: KeyboardEvent) {
  if (ev.key === 'Escape') cancel()
  if (ev.key === 'Delete' && !props.readonly && props.selected) emit('remove', props.selected)
}
function heading(n: FlowNode) {
  const issue = parameterIssue(n)
  if (issue) return '待修复 · ' + issue.message
  const p = n.params
  if (n.op === 'signal' && p.node_id) {
    const id = p.node_id
    return (
      '测点 · ' +
      (p.role === 'label'
        ? '训练标签'
        : unitLabel(twin.data!.signals[id]?.unit) || twin.data!.signals[id]?.source_id || '未绑定')
    )
  }
  if (n.op === 'constant') return '常量 · ' + String(p.value) + ' ' + valueUnit(p.unit)
  if (n.op === 'formula') return '公式 · ' + p.expression
  if (n.op === 'model' && p.version) return '算法 · ' + displayVersion(p.version)
  if (n.op === 'dataset') return '数据集 · ' + Object.keys(n.inputs).length + ' 列'
  if (n.op === 'action') return '仿真 · ' + (p.mode === 'automatic' ? '自动' : '需确认')
  if (n.op === 'convert' && p.unit) return '换算为 ' + p.unit
  return operations[n.op]
}
function caption(view: View, port: string, out = false) {
  let name = port === NEW_PORT ? '＋ 新增' : port
  if (out && port === 'value' && view.n.op !== 'model') name = '输出'
  if (!out && port === 'x' && view.n.op !== 'model') name = '输入'
  return name
}
function outputTitle(n: FlowNode, port: string) {
  const spec = props.validation?.ports[n.id]?.[port]
  return labelOf(n) + ' 的输出 ' + port + (spec ? ' · ' + specLabel(spec) : '')
}
function arrange() {
  emit('arrange')
  nextTick(fit)
}
</script>
<template>
  <div
    ref="surface"
    class="surface"
    :class="{ wiring: wire }"
    :style="overview"
    tabindex="0"
    aria-label="流程画布"
    @keydown="keydown"
    @pointerdown="begin($event, 'pan')"
    @pointermove="motion"
    @pointerup="finish"
    @pointercancel="cancel"
    @wheel.prevent="changeZoom(Math.exp(-$event.deltaY * 0.0015), $event)"
    @dragover.prevent
    @drop.prevent="drop"
  >
    <div class="world" :style="transform">
      <svg aria-hidden="true" class="wires" width="100%" height="100%">
        <path
          v-for="edge in paths"
          :key="edge.to + '.' + edge.port"
          :d="edge.d"
          :class="{ lit: edge.highlight }"
        />
        <path v-if="line" :d="line" class="joining" />
      </svg>
      <div
        v-for="v in table"
        :key="v.n.id"
        class="flow-node"
        :class="{ focused: v.n.id === selected, carried: moving?.id === v.n.id }"
        :style="{
          left: v.n.x + 'px',
          top: v.n.y + 'px',
          height: v.height + 'px',
          width: NODE_WIDTH + 'px',
          '--accent': color(v.n.op),
        }"
        @pointerdown.stop="begin($event, 'move', v.n)"
      >
        <button
          class="node-heading"
          :title="labelOf(v.n) + ' · ' + v.n.id"
          @click="!$event.detail && emit('select', v.n.id)"
        >
          <span class="node-symbol"><component :is="icons[v.n.op]" /></span>
          <span class="caption"
            ><small>{{ heading(v.n) }}</small
            ><strong>{{ labelOf(v.n) }}</strong></span
          >
        </button>
        <button
          v-for="(port, i) in v.left"
          :key="'in.' + port"
          :data-inlet="v.n.id"
          :data-pin="port"
          class="pin inlet"
          :class="{ linked: v.n.inputs[port], full: !v.right.length }"
          :aria-label="labelOf(v.n) + ' 的输入 ' + port"
          :title="port === NEW_PORT ? '添加新输入' : port"
          :style="{ top: PORT_TOP + i * PORT_SPACING + 'px' }"
          @pointerdown.stop
          @click.stop="inlet(v.n, port)"
          @contextmenu.prevent="!readonly && v.n.inputs[port] && emit('connect', v.n.id, port)"
        >
          <i /><span>{{ caption(v, port) }}</span>
        </button>
        <button
          v-for="(port, i) in v.right"
          :key="'out.' + port"
          class="pin outlet"
          :class="{ full: !v.left.length, chosen: wire?.node === v.n.id && wire.port === port }"
          :title="outputTitle(v.n, port)"
          :aria-label="labelOf(v.n) + ' 的输出 ' + port"
          :style="{ top: PORT_TOP + i * PORT_SPACING + 'px' }"
          @pointerdown.stop="begin($event, 'wire', v.n, port)"
          @click.stop="!readonly && !$event.detail && (wire = { node: v.n.id, port })"
        >
          <span>{{ caption(v, port, true) }}</span
          ><i />
        </button>
      </div>
    </div>
    <div v-if="!nodes.length" class="start">
      <Workflow />
      <h2>从一个测点开始</h2>
      <p>添加输入和处理节点，再将结果连接到数据集、计算测点或仿真操作。</p>
      <button v-if="!readonly" class="btn" @pointerdown.stop @click="emit('insert')">
        <Plus />添加节点
      </button>
    </div>
    <div v-if="hint" class="hint-text" @pointerdown.stop>
      {{ hint }}<button v-if="wire" aria-label="取消连线" @click="cancel"><X /></button>
    </div>
    <div class="canvas-tools" @pointerdown.stop>
      <button title="缩小" aria-label="缩小" @click="changeZoom(0.85)"><Minus /></button>
      <button title="恢复 100%" @click="changeZoom(1 / zoom)">{{ Math.round(zoom * 100) }}%</button>
      <button title="放大" aria-label="放大" @click="changeZoom(1 / 0.85)"><Plus /></button>
      <button title="适应画布" aria-label="适应画布" @click="fit"><Maximize /></button>
      <button title="自动布局" aria-label="自动布局" v-if="!readonly" @click="arrange">
        <Network />
      </button>
      <button
        title="删除选中节点"
        aria-label="删除选中节点"
        v-if="!readonly && selected"
        class="remove"
        @click="emit('remove', selected)"
      >
        <Trash2 />
      </button>
    </div>
  </div>
</template>
<style scoped>
.surface {
  flex: 1;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  position: relative;
  background-color: #f5f8fa;
  background-image: radial-gradient(#cad8e2 1px, transparent 1.2px);
  touch-action: none;
  user-select: none;
  cursor: grab;
  outline-offset: -2px;
}
.surface:active {
  cursor: grabbing;
}
.world {
  position: absolute;
  inset: 0;
  transform-origin: 0 0;
}
.wires {
  position: absolute;
  top: 0;
  left: 0;
  overflow: visible;
  pointer-events: none;
  fill: none;
}
.wires path {
  stroke: #88a2b6;
  stroke-width: 2;
  stroke-linecap: round;
}
.wires .lit,
.wires .joining {
  stroke: var(--teal);
  stroke-width: 2.4;
}
.wires .joining {
  stroke-dasharray: 6 5;
}
.flow-node {
  position: absolute;
  border-radius: 10px;
  background: #fff;
  box-shadow:
    0 2px 5px #28476112,
    0 0 0 1px #c4d5df;
  cursor: grab;
}
.flow-node:hover {
  box-shadow:
    0 0 0 1.5px var(--accent),
    0 4px 12px #314e611a;
}
.flow-node.focused,
.flow-node.carried {
  box-shadow:
    0 0 0 2px var(--accent),
    0 0 0 6px color-mix(in srgb, var(--accent), transparent 89%);
  z-index: 1;
}
.flow-node.carried {
  z-index: 2;
  cursor: grabbing;
}
.node-heading {
  display: flex;
  text-align: left;
  justify-content: start;
  width: 100%;
  height: 49px;
  padding: 5px 10px;
  gap: 9px;
  border-bottom: 1px solid #edf2f5;
  cursor: inherit;
}
.node-symbol {
  height: 29px;
  width: 29px;
  border-radius: 7px;
  color: var(--accent);
  flex: none;
  background: color-mix(in srgb, var(--accent), white 89%);
  display: grid;
  place-items: center;
}
.caption {
  min-width: 0;
  line-height: 1.35;
}
.pin span,
.caption > * {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.caption small {
  font-size: 11px;
  color: var(--accent);
}
.caption strong {
  font-size: 14px;
}
.pin {
  position: absolute;
  max-width: 54%;
  font-size: 12px;
  height: 23px;
  transform: translateY(-50%);
  color: #456178;
  gap: 5px;
  padding: 0 4px;
}
.pin.full {
  max-width: 101%;
}
.pin i {
  width: 12px;
  height: 12px;
  border: 2px solid var(--accent);
  border-radius: 50%;
  background: white;
  flex: none;
}
.pin.linked i,
.pin.outlet i {
  background: var(--accent);
  border-color: white;
  box-shadow: 0 0 0 1px var(--accent);
}
.pin:hover i,
.pin.chosen i,
.wiring .inlet i {
  box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent), transparent 80%);
}
.inlet {
  left: -10px;
  cursor: crosshair;
}
.outlet {
  right: -10px;
  cursor: crosshair;
}
.canvas-tools,
.hint-text {
  display: flex;
  align-items: center;
  position: absolute;
  left: 14px;
  font-size: 12px;
  cursor: default;
}
.canvas-tools {
  bottom: 12px;
  background: white;
  box-shadow: 0 2px 7px #2a44551c;
  border: 1px solid #d0dfe5;
  border-radius: 7px;
  padding: 3px;
}
.canvas-tools button {
  min-width: 30px;
  padding: 5px;
  height: 29px;
  border-radius: 4px;
}
.canvas-tools button:hover {
  background: var(--faint);
}
.hint-text {
  gap: 7px;
  left: 12px;
  top: 11px;
  color: var(--muted);
  background: #f5f8fae6;
  padding: 3px 6px;
  border-radius: 5px;
}
.wiring .hint-text {
  background: var(--teal);
  color: white;
}
.wiring .hint-text button {
  color: white;
}
.start {
  position: absolute;
  width: min(310px, 90%);
  top: 45%;
  left: 50%;
  transform: translate(-50%, -50%);
  display: grid;
  justify-items: center;
  gap: 11px;
  color: var(--muted);
  text-align: center;
  font-size: 13px;
}
.start > svg {
  width: 38px;
  height: 38px;
  color: var(--teal);
}
.start h2 {
  font-size: 17px;
  color: var(--ink);
}
</style>
