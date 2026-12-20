<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { Box, Plus, Pencil, ChevronRight, Network, Activity, Boxes } from 'lucide-vue-next'
import EntityTree from '../components/EntityTree.vue'
import RelationEditor from '../components/RelationEditor.vue'
import RelationGraph from '../components/RelationGraph.vue'
import NodePanel from '../components/NodePanel.vue'
import ModelTabs from '../components/ModelTabs.vue'
import { histories, type EdgeDraft, type Edge } from '../../../shared/model'
const signalTypes = { number: '数值', boolean: '布尔', string: '文本', waveform: '波形' }
const qualities: Record<string, string> = {
  good: '有效',
  stale: '过期',
  bad: '异常',
  unavailable: '不可用',
}
import { useTwin } from '../../../shared/stores/useTwin'
const twin = useTwin()
const { data, index, selected, readings, busy } = storeToRefs(twin)
const { save, tell } = twin
const route = useRoute(),
  router = useRouter()
const graph = computed({
  get: () => route.name === 'graph',
  set: (v) => router.push({ name: v ? 'graph' : 'instances', query: { id: selected.value } }),
})
const mobileTree = ref(false)
const preset = ref<string>()
function startCreate(id: unknown) {
  if (typeof id === 'string' && index.value?.types.has(id)) {
    preset.value = id
    panel.value = 'new'
    router.replace({ name: 'instances', query: { id: selected.value || undefined } })
  }
}
const panel = ref<'new' | 'edit' | 'delete' | 'sample'>()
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

function pick(id: string) {
  mobileTree.value = false
  router.push({ name: graph.value ? 'graph' : 'instances', query: { id } })
}
watch(
  [index, () => route.query.id],
  ([now, key]) => {
    if (!now || !['instances', 'graph'].includes(String(route.name))) return
    const id = typeof key === 'string' ? key : selected.value
    const next = now.nodes.has(id) ? id : (now.children.get(null)?.[0]?.node_id ?? '')
    if (next !== selected.value) {
      editor.value = undefined
      panel.value = undefined
    }
    selected.value = next
    if (id !== next) router.replace({ name: route.name!, query: { id: next || undefined } })
  },
  { immediate: true },
)
watch(() => route.query.create, startCreate, { immediate: true })
function closePanel() {
  panel.value = undefined
  preset.value = undefined
}
function done(id: string) {
  preset.value = undefined
  panel.value = undefined
  pick(id)
}
function open(original?: Edge, remove = false) {
  problem.value = ''
  editor.value = { original, remove, modelId: data.value!.model_id }
}
async function submit(edge: EdgeDraft) {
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
  <main v-if="data && index">
    <div v-if="mobileTree" class="shade" @click="mobileTree = false" />
    <EntityTree
      v-if="focus"
      :class="{ visible: mobileTree }"
      :focus="focus"
      :index="index"
      :signals="data.signals"
      @pick="pick"
    />
    <div class="workspace">
      <ModelTabs @sidebar="mobileTree = !!focus" />
      <section v-if="!focus || !type" class="welcome">
        <div class="tile"><Boxes /></div>
        <h1>当前模型还没有实例</h1>
        <p>
          {{
            index.types.size
              ? '选择已定义的类型，创建第一个根实例。'
              : '请先定义实体类型和属性，再创建实例。'
          }}
        </p>
        <button v-if="index.types.size" class="btn primary" @click="panel = 'new'">
          <Plus />新建实例
        </button>
        <button v-else class="btn primary" @click="router.push('/types')">前往实体类型</button>
      </section>
      <div v-else class="body" :class="{ graph }">
        <div class="pad" :key="focus.node_id + graph">
          <div class="crumb">
            <template v-for="n in index.path(focus)" :key="n.node_id">
              <button v-if="n !== focus" class="text" @click="pick(n.node_id)">
                {{ n.name }}<ChevronRight />
              </button>
              <strong v-else>{{ n.name }}</strong>
            </template>
            <div class="spacer" />
            <div v-if="!graph" class="ops">
              <button class="btn primary" @click="panel = 'new'"><Plus />新建实例</button>
              <button class="btn" @click="panel = 'edit'"><Pencil />编辑实例</button
              ><button class="remove" @click="panel = 'delete'">删除</button>
            </div>
            <div v-else class="graph-tools">
              <button class="btn" @click="graph = false">查看实例</button>
              <button class="btn primary" @click="open()"><Plus />新增关系</button>
            </div>
          </div>
          <section v-if="!graph" class="card summary">
            <div class="identity">
              <span class="tile"><Activity v-if="signal" /><Box v-else /></span>
              <div>
                <h1 :title="focus.node_id">{{ focus.name }}</h1>
                <button
                  class="text"
                  @click="router.push({ name: 'types', query: { id: type.type_id } })"
                >
                  {{ type.name }} · 查看类型
                </button>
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
          <div class="meta-row" v-if="!graph">
            <button
              v-if="signal || children.length"
              class="text"
              @click="router.push({ name: 'live', query: { id: selected } })"
            >
              <Activity />实时监控
            </button>
            <small>ID　{{ focus.node_id }}</small>
            <small v-if="Object.hasOwn(data.connections, selected)"
              >连接状态　{{
                data.connections[selected].online === null
                  ? '未知'
                  : data.connections[selected].online
                    ? '在线'
                    : '离线'
              }}</small
            >
          </div>
          <div v-if="!graph" class="pair" :class="{ split: children.length }">
            <section class="card">
              <div class="bar">
                <h2>
                  静态属性 <b>{{ type.properties.length }}</b>
                </h2>
                <button v-if="type.properties.length" class="text" @click="panel = 'edit'">
                  <Pencil />编辑属性
                </button>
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
                    <td>
                      <button
                        class="text"
                        @click="router.push({ name: 'relations', query: { id: e.relation_type_id } })"
                      >
                        {{ index.kinds.get(e.relation_type_id)?.name }}
                      </button>
                    </td>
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
                  : '请先在「关系类型」中定义关系。'
              }}
            </p>
          </section>
          <section class="card" v-if="!graph && signal">
            <div class="bar">
              <h2>测点快照</h2>
              <small
                >{{ signalTypes[signal.value_type] }} ·
                {{ signal.source_id === 'manual' ? '手工' : signal.source_id }} ·
                {{ histories[signal.history.mode]
                }}{{
                  signal.history.mode === 'interval' ? ' ' + signal.history.interval_seconds + ' 秒' : ''
                }}</small
              >
              <button
                v-if="signal.source_id === 'manual' && signal.value_type !== 'waveform'"
                class="btn primary"
                @click="panel = 'sample'"
              >
                录入观测值
              </button>
            </div>
            <div class="sample" v-if="reading">
              {{ reading.value ?? '—' }} {{ signal.unit }}　<small
                >{{ qualities[reading.quality] ?? reading.quality }} ·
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
                <button
                  class="text"
                  @click="router.push({ name: 'types', query: { id: type.type_id } })"
                >
                  {{ type.name }} · 查看类型
                </button>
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
              <div>
                <button class="text" @click="open(e)">
                  {{ index.kinds.get(e.relation_type_id)?.name }} ·
                  {{ index.nodes.get(e.source_id === selected ? e.target_id : e.source_id)?.name }}
                </button>
              </div>
              <button class="remove" @click="open(e, true)">解除</button>
            </div>
            <p v-if="!direct.length" class="hint">暂无直接关系</p>
          </section>
        </aside>
      </div>
    </div>
    <RelationEditor
      v-if="editor && focus"
      :index="index"
      :focus="focus"
      :original="editor.original"
      :remove="editor.remove"
      :busy="busy"
      :error="problem"
      @close="editor = undefined"
      @submit="submit"
    />

    <NodePanel
      v-if="panel"
      :mode="panel"
      :preset="preset"
      :focus="focus"
      @close="closePanel"
      @done="done"
    />
  </main>
</template>
