<script setup lang="ts">
import { computed, inject, ref, watch } from 'vue'
import { draftKey } from '../derivation'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Database,
  FlaskConical,
  Plus,
  RefreshCw,
  Search,
  Timer,
  Workflow,
} from 'lucide-vue-next'
import { dateTime } from '../../../shared/format'
import { useTwin } from '../../../shared/stores/useTwin'
import FlowEditor from '../components/FlowEditor.vue'
import DatasetInputs from '../components/DatasetInputs.vue'
import FlowThumbnail from '../components/FlowThumbnail.vue'
import TrainingSummary from '../components/TrainingSummary.vue'
import { append, buildDataset, copyPipeline, triggerLabel, type DatasetChoice } from '../graph'
import { key, newId, queryId, useEndpoint } from '../requests'
import type { Algorithms, Capture, Demo, Options, Pipeline } from '../types'

const route = useRoute(),
  router = useRouter(),
  twin = useTwin()
const derived = inject(draftKey)!
const query = (name: string) => queryId(route.query[name])
const source = computed(() => query('id') || query('from'))
const version = computed(() => query('version'))
const template = computed(() => query('new'))
const editing = computed(() => !!(source.value || template.value))
const search = ref('')
const state = ref<'all' | 'active' | 'draft'>('all')
const selections = ref<Record<string, Options>>({})
const picked = ref<DatasetChoice[]>()
watch(
  () => route.fullPath,
  () => (picked.value = undefined),
)
const { data: list, error, loading, reload } = useEndpoint<{ items: Pipeline[] }>('pipelines')
const {
  data: registry,
  error: modelError,
  reload: reloadModels,
} = useEndpoint<Algorithms>('algorithms')
const { data: demo, reload: reloadDemo } = useEndpoint<Demo>(() =>
  registry.value?.optical_demo && !editing.value ? 'optical-demo/status' : '',
)
const {
  data: versions,
  error: versionError,
  loading: loadingVersions,
  reload: reloadVersions,
} = useEndpoint<{ items: Pipeline[] }>(() =>
  source.value ? 'pipelines/' + key(source.value) + '/versions' : '',
)
const { data: capture, error: captureError } = useEndpoint<Capture>(() =>
  template.value === 'dataset' && query('capture') ? 'captures/' + key(query('capture')) : '',
)
const issue = computed(
  () => error.value || versionError.value || modelError.value || captureError.value,
)
const latest = computed(() => list.value?.items.find((p) => p.id === source.value))
const snapshot = computed(() =>
  version.value
    ? versions.value?.items.find((p) => String(p.version) === version.value)
    : latest.value,
)
const hasModel = computed(() =>
  registry.value?.items.find((a) => a.id === query('model') && a.version === version.value),
)
const sourceSignals = computed(() => {
  if (capture.value) return Object.keys(capture.value.signals)
  const values = route.query.signals
  return (Array.isArray(values) ? values : [values]).map(queryId).filter(Boolean)
})
const fromRange = computed<Options | undefined>(() => {
  if (template.value !== 'dataset' || !query('start') || !query('end')) return
  const start = Number(query('start')),
    end = Number(query('end'))
  if (
    start >= end ||
    !Number.isFinite(start) ||
    !Number.isFinite(end) ||
    Math.max(Math.abs(start), Math.abs(end)) >= 253402300800
  )
    return
  return { mode: 'history', start, end }
})
const seed = computed<Pipeline | undefined>(() => {
  if (!template.value) return snapshot.value
  if (template.value === 'derived')
    return derived.value?.pipeline.id === query('draft') ? derived.value.pipeline : undefined
  const id = newId('flow')
  if (template.value === 'clone') {
    const previous = snapshot.value
    if (!previous) return
    return copyPipeline(previous, id)
  }
  const pipe: Pipeline = {
    id,
    version: 0,
    name: '新建流程',
    description: '',
    trigger: { kind: 'manual' },
    nodes: [],
  }
  if (template.value === 'model') {
    if (!hasModel.value) return
    pipe.name = (hasModel.value.name + ' 推理').slice(0, 120)
    append(pipe.nodes, { op: 'model', model: hasModel.value }, { x: 278, y: 96 })
  } else if (template.value === 'dataset') {
    if (!picked.value || (query('capture') && !capture.value)) return
    pipe.name = '训练数据集'
    buildDataset(
      pipe,
      twin.data!.signals,
      picked.value.map((row) => row.id),
      capture.value,
      picked.value,
    )
  } else if (template.value === 'example') {
    pipe.name = '测点计算示例'
    const signal = append(pipe.nodes, { op: 'signal' }, { x: 40, y: 80 })
    const calc = append(pipe.nodes, { op: 'formula' }, { x: 282, y: 55 })
    calc.params.expression = 'a * 2'
    calc.inputs = { a: { node: signal.id, port: 'value' } }
    append(pipe.nodes, { op: 'preview' }, { x: 524, y: 80 }).inputs = {
      x: { node: calc.id, port: 'value' },
    }
  }
  return pipe
})
const filtered = computed(
  () =>
    list.value?.items.filter(
      (pipe) =>
        (state.value === 'all' ||
          (state.value === 'active' ? pipe.enabled : pipe.version !== pipe.published_version)) &&
        [pipe.name, pipe.id, pipe.description]
          .join(' ')
          .toLowerCase()
          .includes(search.value.trim().toLowerCase()),
    ) || [],
)
async function saved(flow: Pipeline) {
  // 先显示已确认的服务端结果。另存新流程时，列表刷新失败也不能丢失刚保存的画布。
  list.value = { items: [flow, ...(list.value?.items ?? []).filter((p) => p.id !== flow.id)] }
  if (template.value || source.value !== flow.id)
    await router.replace({
      name: 'pipelines',
      query: { id: flow.id, session: query('session') || undefined },
    })
  else await reloadVersions()
  await reload()
}
async function archived() {
  await router.replace({ name: 'pipelines' })
  await reload()
}
function refresh() {
  void reload()
  void reloadModels()
  void reloadDemo()
  void reloadVersions()
}
</script>
<template>
  <template v-if="editing">
    <DatasetInputs
      v-if="template === 'dataset' && !picked && (!query('capture') || capture)"
      :key="route.fullPath"
      :capture="capture"
      :ids="sourceSignals"
      :range="fromRange"
      @choose="picked = $event"
    />
    <FlowEditor
      v-else-if="seed && registry"
      :key="route.fullPath"
      :seed="seed"
      :latest="latest"
      :readonly="!!version && !template"
      :versions="versions?.items || []"
      :algorithms="registry"
      :previous="selections[seed.id] || fromRange"
      :session="query('session')"
      :capture="query('capture')"
      :warnings="template === 'derived' ? derived?.warnings : undefined"
      @options="(id, opts) => (selections[id] = opts)"
      @saved="saved"
      @archived="archived"
    />
    <div class="flow-empty" v-else>
      <p v-if="issue" class="flow-info flow-error" role="alert">{{ issue }}</p>
      <p
        v-else-if="
          loading ||
          loadingVersions ||
          !registry ||
          (template === 'dataset' && query('capture') && !capture)
        "
      >
        正在打开画布…
      </p>
      <template v-else-if="template === 'derived'">
        <p>尚未保存的草稿已失效，请从原数据集重新生成。</p>
        <RouterLink :to="{ name: 'datasets' }">返回数据集</RouterLink>
      </template>
      <p v-else>未找到流程、算法或指定版本。</p>
      <RouterLink :to="{ name: 'pipelines' }">返回流程列表</RouterLink>
    </div>
  </template>
  <div v-else class="pad library">
    <div class="flow-title">
      <div>
        <h1>流程编排</h1>
        <small>把测点、数据处理和算法连接起来，按需生成训练数据或运行推理。</small>
      </div>
      <div class="flow-line">
        <button class="icon-btn" aria-label="刷新流程" @click="refresh" :disabled="loading">
          <RefreshCw />
        </button>
        <RouterLink class="btn" :to="{ query: { new: 'dataset' } }"
          ><Database />新建训练集流程</RouterLink
        >
        <RouterLink class="btn primary" :to="{ query: { new: 'blank' } }"
          ><Plus />新建流程</RouterLink
        >
      </div>
    </div>
    <p v-if="issue" class="flow-info flow-error" role="alert">{{ issue }}</p>
    <TrainingSummary v-if="demo?.training_example" :example="demo.training_example" />
    <div v-else-if="registry?.optical_demo" class="flow-info flow-line">
      <FlaskConical :size="17" />隔离仿真环境 · 先在实验归档选择会话或采集新批次，再试运行流程。
      <span class="spacer" /><RouterLink :to="{ name: 'experiments' }"
        >实验归档 <ArrowUpRight
      /></RouterLink>
    </div>
    <template v-if="list?.items.length">
      <div class="flow-line library-tools">
        <label class="search"
          ><Search /><input
            v-model="search"
            aria-label="搜索流程"
            placeholder="搜索名称、ID 或说明"
        /></label>
        <div class="toggles">
          <button :aria-pressed="state === 'all'" @click="state = 'all'">
            全部 {{ list.items.length }}
          </button>
          <button :aria-pressed="state === 'active'" @click="state = 'active'">调度中</button>
          <button :aria-pressed="state === 'draft'" @click="state = 'draft'">有草稿</button>
        </div>
      </div>
      <div class="library-grid" :class="{ showcase: demo?.training_example }">
        <article v-for="p of filtered" :key="p.id" class="card pipeline">
          <RouterLink
            class="open-pipe"
            :to="{ query: { id: p.id } }"
            :aria-label="'编辑 ' + p.name"
          >
            <FlowThumbnail :pipe="p" :models="registry?.items || []" />
            <div class="section-pad">
              <div class="flow-line">
                <h2>{{ p.name }}</h2>
                <span class="spacer" />
                <span
                  class="tag"
                  :data-tone="
                    p.version !== p.published_version ? 'warn' : p.enabled ? 'ok' : 'active'
                  "
                >
                  {{ p.version !== p.published_version ? '草稿' : p.enabled ? '调度中' : '已发布' }}
                  v{{ p.version }}
                </span>
              </div>
              <p>{{ p.description || '暂无用途说明' }}</p>
              <div class="flow-line">
                <small><Workflow :size="14" /> {{ p.nodes.length }} 个节点</small>
                <small><Timer :size="14" /> {{ triggerLabel(p.trigger) }}</small>
              </div>
              <div
                v-if="p.published_version && p.version !== p.published_version"
                class="flow-line"
              >
                <span class="tag" :data-tone="p.enabled ? 'ok' : 'active'">
                  {{ p.enabled ? '调度中' : '已发布' }} v{{ p.published_version }}
                </span>
                <small v-if="p.published_trigger"
                  ><Timer :size="14" /> {{ triggerLabel(p.published_trigger) }}</small
                >
              </div>
            </div>
          </RouterLink>
          <div class="flow-line pipe-foot">
            <small>{{ p.updated_at ? dateTime(p.updated_at) : p.id }}</small
            ><span class="spacer" />
            <RouterLink :to="{ name: 'runs', query: { pipeline: p.id } }"
              ><Activity />记录</RouterLink
            >
            <RouterLink :to="{ query: { id: p.id } }">打开画布<ArrowRight /></RouterLink>
          </div>
        </article>
      </div>
      <p v-if="!filtered.length" class="flow-empty">没有匹配的流程。</p>
    </template>
    <p v-else-if="loading">正在读取流程…</p>
    <section v-else-if="!issue" class="card start-guide">
      <h2>创建第一条流程</h2>
      <div class="guide-grid">
        <div>
          <h3>1　准备输入</h3>
          <p>在实例中建立时序测点并录入观测，或从实验归档选择已有批次。</p>
          <RouterLink :to="{ name: 'instances' }">管理测点 <ArrowRight /></RouterLink>
        </div>
        <div>
          <h3>2　连接并试算</h3>
          <p>从节点库拖入测点和算子，将右侧输出连接到左侧输入。可从“测点 × 2”示例开始。</p>
          <RouterLink :to="{ query: { new: 'example' } }">打开计算示例 <ArrowRight /></RouterLink>
        </div>
        <div>
          <h3>3　发布并运行</h3>
          <p>校验并保存草稿，发布后运行。训练集选历史批处理，推理结果可写入计算测点。</p>
          <RouterLink :to="{ name: 'algorithms' }">注册外部算法 <ArrowRight /></RouterLink>
        </div>
      </div>
    </section>
  </div>
</template>
<style scoped>
.library {
  padding: 24px clamp(14px, 3vw, 50px) 42px;
}
.library .search {
  margin: 0;
  background: white;
  width: min(100%, 310px);
  height: 37px;
}
.library-tools {
  margin-top: 20px;
}
.library-grid,
.guide-grid {
  display: grid;
  gap: 18px;
  grid-template-columns: repeat(auto-fill, minmax(min(340px, 100%), 1fr));
}
.pipeline {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
}
@media (min-width: 1280px) {
  .library-grid.showcase {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
.pipeline:hover {
  border-color: #adcacb;
  box-shadow: 0 3px 10px #1933470b;
}
.open-pipe {
  display: block;
  color: var(--ink);
  font-weight: 400;
  flex: 1;
}
.open-pipe:hover h2 {
  color: var(--teal);
}
.open-pipe .flow-line {
  gap: 7px;
}
.open-pipe p {
  font-size: 13px;
  color: var(--muted);
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.open-pipe small {
  display: inline-flex;
  gap: 5px;
  align-items: center;
  font-size: 12px;
  min-width: 0;
}
.pipe-foot {
  padding: 11px 17px;
  border-top: 1px solid var(--line);
  font-size: 13px;
}
.pipe-foot small {
  font-size: 12px;
}
.start-guide {
  margin-top: 24px;
  padding: 24px;
}
.guide-grid {
  grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr));
  margin-top: 20px;
  gap: 24px;
}
.guide-grid > div {
  padding: 18px;
  background: #f5f9fb;
  border-radius: 9px;
  display: grid;
  gap: 10px;
  align-content: start;
}
.guide-grid h3 {
  color: var(--navy);
}
.guide-grid p {
  font-size: 13px;
  color: var(--muted);
  max-width: 33em;
}
.guide-grid a {
  justify-self: start;
  font-size: 13px;
}
@media (max-width: 565px) {
  .library {
    padding: 13px 12px 26px;
  }
  .start-guide {
    padding: 14px;
  }
}
</style>
