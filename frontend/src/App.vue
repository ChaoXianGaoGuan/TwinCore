<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Box,
  Boxes,
  Network,
  Plus,
  Pencil,
  ChevronRight,
  RefreshCw,
  ExternalLink,
  Activity,
  PanelLeft,
} from 'lucide-vue-next'
import EntityTree from './EntityTree.vue'
import RelationEditor from './RelationEditor.vue'
import RelationGraph from './RelationGraph.vue'
import { indexModel, type Edge } from './model.ts'
import { useTwin } from './useTwin'
declare const __WORKBENCH__: string
const originalUrl = __WORKBENCH__
const { data, readings, connected, error, busy, refresh, save } = useTwin()
const selected = ref(location.hash ? decodeHash() : '')
function decodeHash() {
  try {
    return decodeURIComponent(location.hash.slice(1))
  } catch {
    return ''
  }
}
const graph = ref(false)
const mobileTree = ref(false)
const index = computed(() => data.value && indexModel(data.value))
const focus = computed(() => index.value?.nodes.get(selected.value))
const type = computed(() => focus.value && index.value?.types.get(focus.value.type_id))
const children = computed(() => index.value?.children.get(selected.value) ?? [])
const direct = computed(
  () => index.value?.edges.filter((e) => [e.source_id, e.target_id].includes(selected.value)) ?? [],
)
const signal = computed(() =>
  data.value && Object.hasOwn(data.value.signals, selected.value)
    ? data.value.signals[selected.value]
    : null,
)
const reading = computed(() => readings.value.get(selected.value))
const editor = ref<{ original?: Edge; remove: boolean; modelId: string }>()
const problem = ref('')
const notice = ref('')
let timer = 0
function tell(message: string) {
  notice.value = message
  clearTimeout(timer)
  timer = window.setTimeout(() => (notice.value = ''), 3600)
}
function pick(id: string) {
  selected.value = id
  mobileTree.value = false
  history.replaceState(null, '', '#' + encodeURIComponent(id))
}
watch(
  index,
  (now, old) => {
    if (!now || !data.value) return
    const lost = !now.nodes.has(selected.value)
    if (editor.value && (lost || editor.value.modelId !== data.value.model_id)) {
      editor.value = undefined
      tell('模型已切换或当前实例已删除，请重新选择。')
    }
    if (lost) {
      const parent = old?.nodes.get(selected.value)?.parent_id
      pick(parent && now.nodes.has(parent) ? parent : (now.children.get(null)?.[0]?.node_id ?? ''))
    }
  },
  { immediate: true },
)
function open(original?: Edge, remove = false) {
  problem.value = ''
  editor.value = { original, remove, modelId: data.value!.model_id }
}
async function submit(edge: Edge) {
  const session = editor.value!
  try {
    await save(edge, session.original, session.remove, session.modelId)
    editor.value = undefined
    tell(session.remove ? '关系已解除' : '关系已保存')
  } catch (e) {
    problem.value = e instanceof Error ? e.message : '提交失败，请刷新后重试。'
  }
}
function attribute(id: string, unit: string) {
  const values = data.value?.property_values[selected.value]
  if (!values || !Object.hasOwn(values, id)) return '—'
  const v = values[id]
  return typeof v === 'boolean' ? (v ? '是' : '否') : String(v) + (unit ? ' ' + unit : '')
}
</script>

<template>
  <header>
    <div class="brand">
      <svg viewBox="0 0 36 36" fill="none" stroke-width="4" aria-hidden="true">
        <path d="M17 3 3 17l14 14 6-6-8-8 7-7" stroke="#008278" />
        <path d="M19 33 33 19 19 5l-6 6 8 8-7 7" stroke="#16526b" /></svg
      >TwinCore
    </div>
    <span class="model-name">{{ data?.template.name }}</span>
    <span class="header-tab"><Box />模型</span>
    <div class="spacer" />
    <span class="status" :class="{ offline: !connected || error }">{{
      error ? '读取失败' : connected ? '实时同步' : '正在重连'
    }}</span>
    <button class="refresh" aria-label="刷新模型" title="刷新模型" @click="refresh">
      <RefreshCw />
    </button>
    <a :href="originalUrl" target="_blank" rel="noopener">原工作台 <ExternalLink /></a>
  </header>
  <div v-if="error" class="error" role="alert">{{ error }} <button @click="refresh">重试</button></div>
  <main v-if="data && index && focus && type">
    <div v-if="mobileTree" class="shade" @click="mobileTree = false"></div>
    <EntityTree
      :class="{ visible: mobileTree }"
      :focus="focus"
      :index="index"
      :signals="data.signals"
      @pick="pick"
    />
    <div class="workspace">
      <div class="tabs">
        <button class="toggle" aria-label="打开实体树" @click="mobileTree = true"><PanelLeft /></button>
        <button :class="{ active: !graph }" @click="graph = false"><Boxes />实例管理</button>
        <button :class="{ active: graph }" @click="graph = true"><Network />关系建模</button>
      </div>
      <div class="body" :class="{ graph }">
        <div class="pad" :key="focus.node_id + graph">
          <div class="crumb">
            <template v-for="n in index.path(focus)" :key="n.node_id">
              <button v-if="n !== focus" class="text" @click="pick(n.node_id)">
                {{ n.name }}<ChevronRight />
              </button>
              <strong v-else>{{ n.name }}</strong>
            </template>
            <div class="spacer" />
            <small v-if="!graph" :title="focus.node_id">ID　{{ focus.node_id }}</small>
            <div v-else class="graph-tools">
              <button class="btn" @click="graph = false">查看实例</button>
              <button class="btn primary" @click="open()"><Plus />新增关系</button>
            </div>
          </div>
          <section v-if="!graph" class="card summary">
            <div class="identity">
              <span class="tile"><Activity v-if="signal" /><Box v-else /></span>
              <div>
                <h1>{{ focus.name }}</h1>
                <small>{{ type.name }}</small>
              </div>
            </div>
            <div>
              <small>所属实体</small>
              <button class="text" v-if="focus.parent_id" @click="pick(focus.parent_id)">
                {{ index.nodes.get(focus.parent_id)?.name }}
              </button>
              <strong v-else>根实例</strong>
            </div>
            <div>
              <small>直接下级</small><strong>{{ children.length }}</strong>
            </div>
            <div>
              <small>时序数据</small><strong>{{ signal ? '有' : '无' }}</strong>
            </div>
          </section>
          <div v-if="!graph" class="pair" :class="{ split: children.length }">
            <section class="card">
              <div class="bar">
                <h2>
                  静态属性 <b>{{ type.properties.length }}</b>
                </h2>
              </div>
              <table v-if="type.properties.length" class="properties">
                <thead>
                  <tr>
                    <th>属性名称</th>
                    <th>当前值</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="attr in type.properties" :key="attr.property_id">
                    <td>{{ attr.name }}</td>
                    <td>{{ attribute(attr.property_id, attr.unit) }}</td>
                  </tr>
                </tbody>
              </table>
              <p class="empty" v-else>此类型未定义静态属性</p>
            </section>
            <section class="card" v-if="children.length">
              <div class="bar">
                <h2>
                  下级实体 <b>{{ children.length }}</b>
                </h2>
              </div>
              <table>
                <thead>
                  <tr>
                    <th>名称</th>
                    <th>实体类型</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="n in children" :key="n.node_id">
                    <td>
                      <button class="text" @click="pick(n.node_id)">{{ n.name }}</button>
                    </td>
                    <td>{{ index.types.get(n.type_id)?.name }}</td>
                  </tr>
                </tbody>
              </table>
            </section>
          </div>
          <RelationGraph v-if="graph" :focus="focus" :index="index" @pick="pick" @edit="open" />
          <section v-else class="card">
            <div class="bar">
              <h2>
                直接关系 <b>{{ direct.length }}</b>
              </h2>
              <button class="btn" @click="graph = true"><Network />关系图</button>
              <button class="btn primary" @click="open()"><Plus />新增关系</button>
            </div>
            <div v-if="direct.length" class="scroll">
              <table class="relations">
                <thead>
                  <tr>
                    <th>关系类型</th>
                    <th>起点 / 实体 A</th>
                    <th>方向</th>
                    <th>终点 / 实体 B</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="e in direct" :key="e.relation_id">
                    <td>{{ index.kinds.get(e.relation_type_id)?.name }}</td>
                    <td>
                      <button :class="{ text: e.source_id !== selected }" @click="pick(e.source_id)">
                        {{ index.nodes.get(e.source_id)?.name }}
                      </button>
                    </td>
                    <td>{{ index.kinds.get(e.relation_type_id)?.directed ? '→ 有向' : '— 无向' }}</td>
                    <td>
                      <button :class="{ text: e.target_id !== selected }" @click="pick(e.target_id)">
                        {{ index.nodes.get(e.target_id)?.name }}
                      </button>
                    </td>
                    <td>
                      <div class="ops">
                        <button class="text" @click="open(e)"><Pencil />编辑</button>
                        <button class="remove" @click="open(e, true)">解除</button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="empty" v-else>
              {{
                index.kinds.size
                  ? '暂无直接关系，可新增关系连接实例。'
                  : '请先在原工作台的结构模板中定义关系类型。'
              }}
            </p>
          </section>
          <section class="card" v-if="!graph && signal">
            <div class="bar">
              <h2>测点快照</h2>
              <small>{{ signal.value_type }}</small>
            </div>
            <div class="sample" v-if="reading">
              {{ reading.value ?? '—' }} {{ signal.unit }}　<small
                >{{ reading.quality }} ·
                {{ new Date(reading.collected_at * 1000).toLocaleString() }}</small
              >
            </div>
            <p class="empty" v-else>尚未采样</p>
          </section>
        </div>
        <aside v-if="graph" class="inspector">
          <div class="bar"><h2>实体检查器</h2></div>
          <section>
            <div class="identity">
              <span class="tile"><Box /></span>
              <div>
                <h2>{{ focus.name }}</h2>
                <small>{{ type.name }}</small>
              </div>
            </div>
            <p>
              直接下级 <strong>{{ children.length }}</strong>
            </p>
            <p>
              直接关系 <strong>{{ direct.length }}</strong>
            </p>
          </section>
          <section>
            <h2>直接关系</h2>
            <div v-for="e in direct" :key="e.relation_id" class="edge-item">
              <button class="text" @click="open(e)">
                {{ index.kinds.get(e.relation_type_id)?.name }} ·
                {{ index.nodes.get(e.source_id === selected ? e.target_id : e.source_id)?.name }}
              </button>
              <button class="remove" @click="open(e, true)">解除</button>
            </div>
            <p v-if="!direct.length" class="hint">暂无直接关系</p>
          </section>
        </aside>
      </div>
    </div>
    <RelationEditor
      v-if="editor"
      :index="index"
      :focus="focus"
      :original="editor.original"
      :remove="editor.remove"
      :busy="busy"
      :error="problem"
      @close="editor = undefined"
      @submit="submit"
    />
  </main>
  <section class="welcome" v-else-if="!error">
    <template v-if="data"
      ><div class="tile"><Boxes /></div>
      <h1>当前模型还没有实例</h1>
      <p>在原工作台定义实体类型和关系类型，再创建实例。这里会自动同步。</p>
      <a class="btn primary" :href="originalUrl" target="_blank" rel="noopener"
        >打开原工作台 <ExternalLink /></a
    ></template>
    <p v-else>正在读取模型…</p>
  </section>
  <div v-if="notice" class="toast" role="status">{{ notice }}</div>
  <footer class="bottom">
    <span>TwinCore　/　模型工作台</span
    ><span
      >关系 {{ index?.edges.length ?? 0 }}　 ·　 结构版本 {{ data?.structure_revision ?? '—' }}</span
    >
  </footer>
</template>
