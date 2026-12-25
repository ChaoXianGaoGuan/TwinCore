<script setup lang="ts">
import { computed, ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import {
  Activity,
  Archive,
  ArrowLeft,
  CheckCheck,
  ChevronDown,
  Copy,
  Eye,
  PanelLeft,
  Pause,
  Play,
  Redo2,
  Rocket,
  Save,
  Settings2,
  Timer,
  Undo2,
  X,
} from 'lucide-vue-next'
import Panel from '../../../shared/components/Panel.vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import FlowPalette from './FlowPalette.vue'
import FlowCanvas from './FlowCanvas.vue'
import NodeSettings from './NodeSettings.vue'
import FlowSettings from './FlowSettings.vue'
import RunForm from './RunForm.vue'
import PreviewDialog from './PreviewDialog.vue'
import { key, useCommand } from '../requests'
import {
  append,
  arrange,
  clone,
  connect,
  labelOf,
  nodeView,
  removeNode,
  triggerLabel,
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
const pipe = ref(clone(props.seed))
const models = computed(() => props.algorithms.items)
const canvas = ref<InstanceType<typeof FlowCanvas>>()
const selected = ref<string>()
const active = computed(() => pipe.value.nodes.find((n) => n.id === selected.value))
const narrow = window.matchMedia('(max-width:760px)')
const palette = ref(!props.readonly && !narrow.matches)
const draft = computed(() => {
  const { id, name, description, nodes, trigger } = pipe.value
  return JSON.stringify({ id, name, description, nodes, trigger })
})
const saved = ref(draft.value)
const dirty = computed(() => !props.readonly && draft.value !== saved.value)
const current = computed(() => (props.readonly ? props.latest : pipe.value))
const published = computed(() => current.value?.published_version)
const enabled = computed(() => current.value?.enabled)
const publishedHere = computed(() => published.value === pipe.value.version && !dirty.value)
const canEnable = computed(() => publishedHere.value && pipe.value.trigger.kind !== 'manual')
const validation = ref<Validation>()
const result = ref<Run>()
const labels = computed(() => Object.fromEntries(pipe.value.nodes.map((n) => [n.id, labelOf(n)])))
const notice = ref('')
const hints = ref(props.warnings?.join(' ') || '')
const panel = ref<'settings' | 'publish' | 'schedule' | 'archive' | 'preview' | 'live' | 'report'>()
const { failure, submit, pending } = useCommand()
const locked = computed(() => props.readonly || pending.value)
const previous = ref(props.previous)
let dragged: Item | undefined

// 只记录可编辑内容，版本和发布指针永远取服务端返回值；连续输入合并为同一次撤销。
const past = ref<string[]>([]),
  future = ref<string[]>([])
let restoring = false,
  lastChange = 0
watch(draft, (_, old) => {
  validation.value = undefined
  result.value = undefined
  failure.value = ''
  if (restoring) return
  const time = Date.now()
  if (time - lastChange > 350 || !past.value.length) {
    past.value.push(old)
    if (past.value.length > 40) past.value.shift()
  }
  lastChange = time
  future.value = []
})
async function restore(redo = false) {
  const source = redo ? future.value : past.value,
    dest = redo ? past.value : future.value
  const snapshot = source.pop()
  if (!snapshot || locked.value) return
  dest.push(draft.value)
  restoring = true
  Object.assign(pipe.value, JSON.parse(snapshot))
  lastChange = 0
  await nextTick()
  restoring = false
  if (!active.value) selected.value = undefined
  canvas.value?.fit()
}
function mayLeave() {
  return !dirty.value || window.confirm('当前流程有未保存的修改，确定放弃并离开？')
}
onBeforeRouteLeave(mayLeave)
onBeforeRouteUpdate(mayLeave)
function warn(e: BeforeUnloadEvent) {
  if (dirty.value) {
    e.preventDefault()
    e.returnValue = ''
  }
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
    void restore(k === 'y' || e.shiftKey)
  }
}
onMounted(() => {
  window.addEventListener('beforeunload', warn)
  narrow.addEventListener('change', adapt)
  window.addEventListener('keydown', shortcuts)
})
onBeforeUnmount(() => {
  window.removeEventListener('beforeunload', warn)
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
  lastChange = 0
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
function save() {
  if (locked.value || (!dirty.value && pipe.value.version)) return
  submit(async () => {
    const updated = await request<Pipeline>('pipelines/' + key(pipe.value.id), 'PUT', pipe.value)
    pipe.value = updated
    saved.value = draft.value
    past.value = []
    future.value = []
    if (previous.value) emit('options', updated.id, previous.value)
    emit('saved', updated)
    twin.tell('已保存草稿 v' + updated.version)
  })
}
function validate() {
  submit(async () => {
    validation.value = await request<Validation>('pipelines/validate', 'POST', pipe.value)
    twin.tell('校验通过，点击节点可查看输出端口与类型')
  })
}
function release() {
  const confirm = panel.value
  submit(async () => {
    const path = 'pipelines/' + key(pipe.value.id)
    if (confirm === 'archive') {
      await request(path + '?version=' + pipe.value.version, 'DELETE')
      panel.value = undefined
      emit('archived')
      twin.tell('流程已归档')
      return
    }
    const publish = confirm === 'publish'
    const updated = await request<Pipeline>(
      path + (publish ? '/publish' : '/enabled'),
      'POST',
      publish
        ? { version: pipe.value.version }
        : { enabled: !enabled.value, version: published.value },
    )
    pipe.value = updated
    saved.value = draft.value
    panel.value = undefined
    emit('saved', updated)
    twin.tell(
      publish
        ? '已发布 v' + updated.published_version
        : updated.enabled
          ? '调度已启用'
          : '调度已暂停',
    )
  })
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
function version(v: string) {
  router.push({ name: 'pipelines', query: { id: pipe.value.id, version: v || undefined } })
}
function fork() {
  router.push({
    name: 'pipelines',
    query: { new: 'clone', from: pipe.value.id, version: pipe.value.version },
  })
}
function applySettings(data: Pick<Pipeline, 'name' | 'description' | 'trigger' | 'id'>) {
  Object.assign(pipe.value, data)
  panel.value = undefined
}
</script>
<template>
  <section class="flow-editor">
    <div class="editor-top">
      <button
        class="icon-btn"
        title="返回流程列表"
        aria-label="返回流程列表"
        @click="router.push({ name: 'pipelines' })"
      >
        <ArrowLeft />
      </button>
      <button
        class="pipe-name"
        :disabled="readonly || pending"
        @click="open('settings')"
        title="流程设置"
      >
        <strong>{{ pipe.name }}</strong
        ><Settings2 v-if="!readonly" />
      </button>
      <span v-if="readonly" class="tag">版本快照</span>
      <span
        v-else
        class="tag"
        :data-tone="dirty || !pipe.version ? 'warn' : publishedHere ? 'ok' : ''"
      >
        {{ dirty || !pipe.version ? '未保存' : publishedHere ? '已发布' : '草稿' }}
      </span>
      <label v-if="pipe.version" class="choose-version">
        <span>v{{ pipe.version }}</span
        ><ChevronDown :size="13" />
        <select
          :value="readonly ? String(pipe.version) : ''"
          aria-label="切换流程版本"
          @change="version(($event.target as HTMLSelectElement).value)"
        >
          <option value="">返回编辑 · 最新版本</option>
          <option v-for="v in versions" :key="v.version" :value="String(v.version)">
            v{{ v.version }} {{ v.version === published ? '· 当前发布' : '' }}
          </option>
        </select>
      </label>
      <span class="spacer" />
      <div class="editor-actions">
        <button class="btn" :disabled="pending" @click="validate"><CheckCheck />校验</button>
        <button class="btn" :disabled="pending" @click="open('preview')"><Eye />试运行</button>
        <template v-if="!readonly">
          <button
            class="btn"
            :class="{ primary: dirty || !pipe.version }"
            title="Ctrl + S"
            :disabled="pending || (!!pipe.version && !dirty)"
            @click="save"
          >
            <Save />保存草稿
          </button>
          <button
            class="btn"
            :class="{ primary: !dirty && !!pipe.version && !publishedHere }"
            :disabled="pending || dirty || !pipe.version || publishedHere"
            @click="open('publish')"
          >
            <Rocket />发布
          </button>
        </template>
        <button v-else class="btn" @click="version('')">编辑最新版</button>
        <button class="btn primary" :disabled="pending || !publishedHere" @click="open('live')">
          <Play />运行
        </button>
      </div>
    </div>
    <div class="editor-sub">
      <template v-if="!readonly">
        <button
          class="icon-btn"
          :aria-pressed="palette"
          title="节点库"
          aria-label="节点库"
          @click="showPalette(!palette)"
        >
          <PanelLeft />
        </button>
        <button
          class="icon-btn"
          :disabled="pending || !past.length"
          @click="restore()"
          title="撤销"
          aria-label="撤销"
        >
          <Undo2 />
        </button>
        <button
          class="icon-btn"
          :disabled="pending || !future.length"
          @click="restore(true)"
          title="重做"
          aria-label="重做"
        >
          <Redo2 />
        </button>
        <button
          class="icon-btn"
          aria-label="流程设置"
          title="流程设置"
          :disabled="pending"
          @click="open('settings')"
        >
          <Settings2 />
        </button>
      </template>
      <span class="trigger"><Timer :size="14" />{{ triggerLabel(pipe.trigger) }}</span>
      <span v-if="published && !publishedHere" class="tag">已发布 v{{ published }}</span>
      <button
        v-if="(canEnable || enabled) && !readonly"
        class="schedule"
        :disabled="pending || dirty"
        @click="open('schedule')"
      >
        <Pause v-if="enabled" /><Play v-else />{{ enabled ? '暂停调度' : '启用调度' }}
      </button>
      <span class="tag" v-if="enabled" data-tone="ok">调度中</span>
      <span class="spacer" />
      <span v-if="validation" class="tag" data-tone="ok"
        >{{ validation.order.length }} 个节点校验通过</span
      >
      <button v-if="result" class="text" @click="open('report')">试运行结果</button>
      <button
        v-if="pipe.version"
        title="复制已保存版本"
        aria-label="复制已保存版本"
        class="icon-btn"
        :disabled="dirty"
        @click="fork"
      >
        <Copy />
      </button>
      <RouterLink v-if="pipe.version" :to="{ name: 'runs', query: { pipeline: pipe.id } }"
        ><Activity />运行记录</RouterLink
      >
      <button
        v-if="!readonly && pipe.version"
        class="icon-btn"
        title="归档流程"
        aria-label="归档流程"
        :disabled="enabled || dirty || pending"
        @click="open('archive')"
      >
        <Archive />
      </button>
    </div>
    <div v-if="notice || (failure && !panel)" role="alert" class="flow-info flow-error flow-line">
      {{ notice || failure }}<span class="spacer" />
      <button aria-label="关闭提示" @click="notice = failure = ''"><X /></button>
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
    <Panel
      v-if="panel === 'publish'"
      title="发布流程"
      action="确认发布"
      :busy="pending"
      :error="failure"
      @close="open(undefined)"
      @submit="release"
    >
      <h2>{{ pipe.name }} · v{{ pipe.version }}</h2>
      <p>{{ pipe.nodes.length }} 个节点 · {{ triggerLabel(pipe.trigger) }}</p>
      <p class="flow-info">
        发布时将校验输入、算法与输出绑定。{{
          published ? '本次将替换已发布的 v' + published + '。' : ''
        }}发布后需单独启用调度。
      </p>
    </Panel>
    <Panel
      v-if="panel === 'schedule'"
      :title="enabled ? '暂停调度' : '启用调度'"
      :action="enabled ? '确认暂停' : '确认启用'"
      :busy="pending"
      :error="failure"
      @close="open(undefined)"
      @submit="release"
    >
      <h2>{{ pipe.name }} · v{{ published }}</h2>
      <p class="flow-info" v-if="enabled">
        暂停后将不再自动触发。已经开始的运行请在运行记录中查看。
      </p>
      <p class="flow-info flow-warn" v-else>
        触发条件为
        {{ triggerLabel(pipe.trigger) }}。启用后会自动实时运行，按配置更新计算测点或发起仿真操作。
      </p>
    </Panel>
    <Panel
      v-if="panel === 'archive'"
      title="归档流程"
      action="确认归档"
      danger
      :busy="pending"
      :error="failure"
      @close="open(undefined)"
      @submit="release"
    >
      <h2>{{ pipe.name }}</h2>
      <p class="flow-info flow-warn">归档后流程将从当前列表移除，无法再调度或运行。</p>
    </Panel>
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
.editor-top,
.editor-actions,
.editor-sub {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.editor-top,
.editor-sub {
  background: white;
  border-bottom: 1px solid var(--line);
  padding: 10px 16px;
}
.editor-sub {
  padding: 4px 16px;
  gap: 6px;
  font-size: 13px;
  min-height: 39px;
}
.editor-sub .icon-btn[aria-pressed='true'] {
  color: var(--teal);
  background: var(--soft);
}
.editor-sub .schedule {
  color: var(--teal);
  margin-left: 5px;
}
.editor-sub .trigger {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted);
  max-width: 220px;
  overflow-wrap: anywhere;
}
.pipe-name {
  min-width: 0;
  max-width: min(30vw, 350px);
  justify-content: start;
  font-size: 16px;
}
.pipe-name:disabled {
  opacity: 1;
}
.pipe-name strong {
  white-space: nowrap;
  max-width: 100%;
  text-overflow: ellipsis;
  overflow: hidden;
}
.pipe-name svg {
  color: var(--muted);
}
.choose-version {
  display: flex;
  position: relative;
  align-items: center;
  gap: 3px;
  font-size: 13px;
  color: var(--muted);
}
.choose-version select {
  position: absolute;
  inset: 0;
  width: 100%;
  opacity: 0;
  cursor: pointer;
}
.choose-version:focus-within {
  outline: 2px solid var(--teal);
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
@media (max-width: 1100px) {
  .editor-top {
    padding: 7px 10px;
    gap: 5px;
  }
  .editor-sub {
    padding: 4px 10px;
  }
  .editor-actions {
    gap: 4px;
  }
  .editor-actions .btn {
    padding: 6px 9px;
  }
}
@media (max-width: 760px) {
  .pipe-name {
    max-width: 50vw;
  }
  .editor-top {
    gap: 5px;
    padding: 4px 6px 7px;
  }
  .editor-sub {
    gap: 4px;
    padding: 2px 6px;
    min-height: 35px;
    flex-wrap: nowrap;
    overflow: auto;
    flex: none;
  }
  .editor-sub > * {
    flex: none;
    white-space: nowrap;
  }
  .editor-actions {
    width: 100%;
    flex-wrap: nowrap;
    overflow: auto;
  }
  .editor-actions .btn {
    flex: 1;
  }
  .editor-actions .btn svg {
    display: none;
  }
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
