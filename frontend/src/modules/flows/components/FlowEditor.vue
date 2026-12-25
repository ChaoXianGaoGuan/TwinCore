<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { X } from 'lucide-vue-next'
import FlowToolbar from './FlowToolbar.vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import FlowPalette from './FlowPalette.vue'
import FlowCanvas from './FlowCanvas.vue'
import NodeSettings from './NodeSettings.vue'
import FlowSettings from './FlowSettings.vue'
import RunForm from './RunForm.vue'
import PreviewDialog from './PreviewDialog.vue'
import { key, newId, useCommand } from '../requests'
import { parameterIssue } from '../draftParameters'
import { useFlowDraft } from '../useFlowDraft'
import {
  append,
  arrange,
  clone,
  connect,
  copyPipeline,
  labelOf,
  nodeView,
  removeNode,
  type Item,
  type Position,
} from '../graph'
import type { Algorithms, Link, Options, Pipeline, Run, Validation } from '../types'

const props = defineProps<{
  seed: Pipeline
  latest?: Pipeline
  versions: Pipeline[]
  algorithms: Algorithms
  readonly?: boolean
  session?: string
  capture?: string
  previous?: Options
  warnings?: string[]
}>()
const emit = defineEmits<{
  saved: [flow: Pipeline]
  archived: []
  options: [flow: string, opts: Options]
}>()
const router = useRouter(),
  twin = useTwin()
const { pipe, snapshot, dirty, past, future, replace, restore, separateEdit } = useFlowDraft(
  props.seed,
)
const models = computed(() => props.algorithms.items)
const canvas = ref<InstanceType<typeof FlowCanvas>>()
const selected = ref<string>()
const active = computed(() => pipe.value.nodes.find((n) => n.id === selected.value))
const narrow = window.matchMedia('(max-width:760px)')
const palette = ref(!props.readonly && !narrow.matches)
const issue = computed(() => {
  for (const node of pipe.value.nodes) {
    const problem = parameterIssue(node)
    if (problem) return { node, message: problem.message }
  }
})
const validation = ref<Validation>()
const result = ref<Run>()
const labels = computed(() => Object.fromEntries(pipe.value.nodes.map((n) => [n.id, labelOf(n)])))
const notice = ref('')
const hints = ref(props.warnings?.join(' ') || '')
const panel = ref<'settings' | 'preview' | 'live' | 'report'>()
const { failure, submit, pending } = useCommand()
const command = ref<'save' | 'validate' | 'reload'>()
const locked = computed(() => props.readonly || pending.value)
const previous = ref(props.previous)
let dragged: Item | undefined

watch(snapshot, () => {
  validation.value = undefined
  result.value = undefined
  failure.value = ''
})
async function undo(redo = false) {
  if (locked.value) return
  await restore(redo)
  if (!active.value) selected.value = undefined
  canvas.value?.fit()
}
function adapt() {
  if (narrow.matches) palette.value = false
}
function shortcuts(e: KeyboardEvent) {
  if (
    panel.value ||
    locked.value ||
    !(e.ctrlKey || e.metaKey) ||
    document.querySelector('dialog[open]')
  )
    return
  const k = e.key.toLowerCase()
  if (k === 's') {
    e.preventDefault()
    save()
    return
  }
  if ((e.target as HTMLElement)?.closest('input,select,textarea,[contenteditable]')) return
  if (k === 'z' || k === 'y') {
    e.preventDefault()
    void undo(k === 'y' || e.shiftKey)
  }
}
onMounted(() => {
  narrow.addEventListener('change', adapt)
  window.addEventListener('keydown', shortcuts)
})
onBeforeUnmount(() => {
  narrow.removeEventListener('change', adapt)
  window.removeEventListener('keydown', shortcuts)
})
function select(id?: string, reveal = false) {
  selected.value = id
  if (id && window.innerWidth < 1100) palette.value = false
  if (id && reveal) nextTick(() => canvas.value?.reveal(id))
}
function showPalette(show: boolean) {
  palette.value = show
  if (show && window.innerWidth < 1100) selected.value = undefined
}
function guard(fn: () => void) {
  if (locked.value) return
  notice.value = ''
  separateEdit()
  try {
    fn()
  } catch (e) {
    notice.value = (e as Error).message
  }
}
function add(item?: Item, at?: Position, original?: string) {
  dragged = undefined
  if (!item) return
  guard(() => {
    const nodes = pipe.value.nodes
    const src = nodes.find((n) => n.id === original)
    const position = at || { ...(canvas.value?.insertionPoint() ?? { x: 40, y: 32 }) }
    if (!at && nodes.length) {
      if (src)
        Object.assign(position, { x: src.x, y: src.y + nodeView(src, models.value).height + 35 })
      else if (active.value) {
        const a = active.value
        Object.assign(position, {
          x: a.x + (a.op === item.op ? 0 : 242),
          y: a.y + (a.op === item.op ? nodeView(a, models.value).height + 35 : 0),
        })
      }
      while (
        nodes.some(
          (n) =>
            Math.abs(n.x - position.x) < 199 &&
            n.y + nodeView(n, models.value).height + 14 > position.y &&
            n.y < position.y + 106,
        )
      )
        position.y += 120
    }
    const signal = item.signal ? twin.data!.signals[item.signal] : undefined
    const title = item.signal ? twin.index!.shortLabel(item.signal) : undefined
    const added = append(nodes, item, position, signal, title)
    if (src)
      Object.assign(added, {
        name: (labelOf(src) + ' 副本').slice(0, 120),
        params: clone(src.params),
        inputs: clone(src.inputs),
      })
    select(added.id, true)
  })
}
function duplicate(id: string) {
  const n = pipe.value.nodes.find((row) => row.id === id)
  if (n) add({ op: n.op }, undefined, id)
}
function discard(id: string) {
  guard(() => {
    removeNode(pipe.value.nodes, id)
    select()
  })
}
function move(id: string, pos: Position) {
  guard(() => {
    const node = pipe.value.nodes.find((n) => n.id === id)
    if (node) Object.assign(node, pos)
  })
}
function link(id: string, port: string, value?: Link) {
  guard(() => {
    const node = pipe.value.nodes.find((n) => n.id === id)
    if (node) connect(pipe.value.nodes, node, port, value)
  })
}
function open(v: typeof panel.value) {
  notice.value = failure.value = ''
  panel.value = v
}
function save(asCopy = false) {
  if (locked.value || (!asCopy && !dirty.value && pipe.value.version)) return
  notice.value = ''
  command.value = 'save'
  submit(async () => {
    const draft = asCopy ? copyPipeline(pipe.value, newId('flow')) : pipe.value
    const updated = await request<Pipeline>('pipelines/' + key(draft.id), 'PUT', draft)
    await replace(updated)
    if (previous.value) emit('options', updated.id, previous.value)
    emit('saved', updated)
    twin.tell(asCopy ? '已另存为新流程，原流程未改动' : '已保存草稿 v' + updated.version)
  })
}
function reloadDraft() {
  if (locked.value || !pipe.value.version) return
  if (dirty.value && !window.confirm('重载将放弃本地修改。确定读取服务器上的最新版本？')) return
  command.value = 'reload'
  submit(async () => {
    const latest = await request<Pipeline>('pipelines/' + key(pipe.value.id))
    selected.value = undefined
    notice.value = hints.value = ''
    await replace(latest)
    canvas.value?.fit()
    emit('saved', latest)
    twin.tell('已重载服务器版本 v' + latest.version)
  })
}
function validate() {
  notice.value = ''
  command.value = 'validate'
  validation.value = undefined
  submit(async () => {
    validation.value = await request<Validation>('pipelines/validate', 'POST', pipe.value)
    twin.tell('校验通过，点击节点可查看输出端口与类型')
  })
}
async function syncRelease(updated: Pipeline, published: boolean) {
  if (published) await replace(updated)
  else {
    // 启停只改变发布版。其他窗口的新草稿不能覆盖本地修改或提升当前基准版本。
    const { enabled, published_version, published_trigger } = updated
    Object.assign(pipe.value, { enabled, published_version, published_trigger })
  }
  emit('saved', updated)
}
function executed(run: Run, opts: Options) {
  previous.value = opts
  emit('options', pipe.value.id, opts)
  if (panel.value === 'preview') {
    result.value = run
    panel.value = 'report'
  } else {
    panel.value = undefined
    router.push({ name: 'runs', query: { id: run.id, pipeline: pipe.value.id } })
  }
}
function applySettings(data: Pick<Pipeline, 'name' | 'description' | 'trigger' | 'id'>) {
  separateEdit()
  Object.assign(pipe.value, data)
  panel.value = undefined
}
</script>
<template>
  <section class="flow-editor">
    <FlowToolbar
      :pipe="pipe"
      :latest="latest"
      :versions="versions"
      :readonly="readonly"
      :dirty="dirty"
      :busy="pending"
      :palette="palette"
      :can-undo="!!past.length"
      :can-redo="!!future.length"
      :validated="validation?.order.length"
      :has-result="!!result"
      @save="save"
      @reload="reloadDraft"
      @validate="validate"
      @toggle-palette="showPalette(!palette)"
      @undo="undo"
      @open="open"
      @updated="syncRelease"
      @archived="emit('archived')"
    />
    <div v-if="notice || (failure && !panel)" role="alert" class="flow-info flow-error flow-line">
      {{ notice || failure }}
      <span v-if="failure && command === 'save'">
        本地修改已保留，可另存为新流程{{ pipe.version ? '或重载服务器版本' : '' }}。
      </span>
      <span class="spacer" />
      <button aria-label="关闭提示" @click="notice = failure = ''"><X /></button>
    </div>
    <div v-if="issue" class="flow-info flow-error flow-line" role="alert">
      {{ labelOf(issue.node) }} · {{ issue.message }}
      <button class="text" @click="select(issue.node.id, true)">定位异常节点</button>
    </div>
    <div v-if="validation?.warnings?.length" class="flow-info flow-warn" role="status">
      {{ validation.warnings.join(' ') }}
    </div>
    <div v-if="hints" class="flow-info flow-warn flow-line">
      {{ hints }}<span class="spacer" /><button aria-label="关闭派生说明" @click="hints = ''">
        <X />
      </button>
    </div>
    <div class="drawing">
      <FlowPalette
        v-if="palette && !readonly"
        :models="models"
        @add="add"
        @drag="dragged = $event"
        @hide="showPalette(false)"
      />
      <FlowCanvas
        ref="canvas"
        :nodes="pipe.nodes"
        :models="models"
        :selected="selected"
        :validation="validation"
        :readonly="locked"
        @select="select"
        @move="move"
        @drop="add(dragged, $event)"
        @connect="link"
        @arrange="guard(() => arrange(pipe.nodes, models))"
        @remove="discard"
        @insert="showPalette(true)"
      />
      <NodeSettings
        v-if="active"
        :key="active.id"
        :n="active"
        :nodes="pipe.nodes"
        :models="models"
        :readonly="locked"
        :simulation="algorithms.simulation"
        :validation="validation"
        :result="result"
        @focusin="separateEdit"
        @change.capture="separateEdit"
        @close="select()"
        @remove="discard"
        @duplicate="duplicate"
        @select="select($event, true)"
        @connect="link"
      />
    </div>
    <FlowSettings
      v-if="panel === 'settings'"
      :pipe="pipe"
      @close="panel = undefined"
      @apply="applySettings"
    />
    <RunForm
      v-if="panel === 'preview' || panel === 'live'"
      :preview="panel === 'preview'"
      :pipe="pipe"
      :session="session"
      :capture="capture"
      :previous="previous"
      :simulation="algorithms.simulation"
      :optical-demo="algorithms.optical_demo"
      @close="panel = undefined"
      @done="executed"
    />
    <PreviewDialog
      v-if="panel === 'report' && result"
      :result="result"
      :labels="labels"
      @close="panel = undefined"
      @repeat="open('preview')"
    />
  </section>
</template>
<style scoped>
.flow-editor {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.flow-editor .flow-error {
  border-radius: 0;
  max-height: 120px;
  overflow: auto;
  font-size: 13px;
}
.drawing {
  position: relative;
  display: flex;
  flex: 1;
  min-width: 0;
  min-height: 0;
}
.drawing .palette {
  flex: none;
  width: clamp(196px, 15vw, 238px);
}
.drawing .node-settings {
  flex: none;
  width: clamp(262px, 21vw, 324px);
}
@media (max-width: 760px) {
  .drawing .palette,
  .drawing .node-settings {
    position: absolute;
    top: 0;
    z-index: 3;
    box-shadow: 0 7px 15px #173a5321;
  }
  .drawing .palette {
    left: 0;
    width: min(240px, 78vw);
  }
  .drawing .node-settings {
    right: 0;
    width: min(310px, 85vw);
  }
}
</style>
