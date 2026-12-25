<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { Box, Plus, Pencil, ChevronRight, Activity, Boxes } from 'lucide-vue-next'
import Panel from '../../../shared/components/Panel.vue'
import EntityTree from '../../../shared/components/EntityTree.vue'
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import RelationEditor from '../components/RelationEditor.vue'
import RelationGraph from '../components/RelationGraph.vue'
import NodePanel from '../../../shared/components/NodePanel.vue'
import DirectRelations from '../components/DirectRelations.vue'
import SignalSnapshot from '../components/SignalSnapshot.vue'
import ModelTabs from '../components/ModelTabs.vue'
import type { EdgeDraft, Edge } from '../../../shared/model'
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
const measurements = computed(() =>
  [...(index.value?.measurements.get(selected.value) ?? [])].map(
    (id) => index.value!.nodes.get(id)!,
  ),
)
const folder = computed(() => index.value?.groups.get(selected.value))
const members = ref<string[]>([])
const measure = ref(false)
const actions = { create: '新建组合', edit: '编辑组合', move: '移动到组合', dissolve: '解散组合' }
type Action = keyof typeof actions
const form = ref<{
  action: Action
  name: string
  description: string
  parent_group_id: string | null
  group_id?: string
  members: string[]
  model_id: string
  revision: number
}>()
const groupError = ref('')
function organize(action: Action, ids = members.value, destination?: string | null) {
  const g = folder.value
  groupError.value = ''
  const target =
    destination !== undefined ? destination : (g?.group_id ?? focus.value?.group_id ?? null)
  const invalid =
    target && index.value!.path(index.value!.rows.get(target)!).some((n) => ids.includes(n.node_id))
  form.value = {
    action,
    model_id: data.value!.model_id,
    revision: data.value!.structure_revision,
    group_id: ['edit', 'dissolve'].includes(action) ? g?.group_id : undefined,
    members: ['create', 'move'].includes(action) ? [...ids] : [],
    name: action === 'edit' ? g!.name : '',
    description: action === 'edit' ? g!.description : '',
    parent_group_id: action === 'create' || action === 'move' ? (invalid ? null : target) : null,
  }
}
function dropItems(ids: string[], target: string) {
  if (index.value!.path(index.value!.rows.get(target)!).some((n) => ids.includes(n.node_id)))
    return tell('无法把组合拖入自身的下级')
  if (index.value!.groups.has(target)) organize('move', ids, target)
  else organize('create', [...ids, target], index.value!.nodes.get(target)!.group_id)
}
async function submitGroup() {
  const command = form.value!
  const parent = folder.value?.parent_group_id
  try {
    const result = await twin.mutate<{ group_id: string | null }>(data.value!, 'groups', 'POST', {
      ...command,
      name: command.name.trim() || undefined,
    })
    members.value = []
    form.value = undefined
    tell(actions[command.action] + '成功')
    pick(
      command.action === 'dissolve'
        ? (parent ?? '')
        : (result.group_id ?? command.parent_group_id ?? command.members[0]),
    )
  } catch (e) {
    groupError.value = (e as Error).message
  }
}
function addMeasurement() {
  if (
    ![...index.value!.types.values()].some((t) => t.capabilities.timeseries_signal !== 'disabled')
  )
    return tell('请先创建具有时序数据能力的实体类型')
  measure.value = true
  panel.value = 'new'
}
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
function syncSelection() {
  const now = index.value
  if (!now || !['instances', 'graph'].includes(String(route.name))) return
  members.value = members.value.filter((id) => now.rows.has(id))
  // 编辑器持有打开时的快照。远端删除不应销毁本地草稿或将它移到下个实例。
  if (panel.value === 'edit') return
  const key = route.query.id
  const id = typeof key === 'string' ? key : selected.value
  const next = now.rows.has(id) ? id : (now.children.get(null)?.[0]?.node_id ?? '')
  if (next !== selected.value) {
    measure.value = false
    editor.value = undefined
    panel.value = undefined
  }
  selected.value = next
  if (id !== next) router.replace({ name: route.name!, query: { id: next || undefined } })
}
watch([index, () => route.query.id], syncSelection, { immediate: true })
watch(() => route.query.create, startCreate, { immediate: true })
function closePanel() {
  measure.value = false
  panel.value = undefined
  preset.value = undefined
  syncSelection()
}
function done(id: string) {
  measure.value = false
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
      v-model:members="members"
      :organize="!graph"
      @drop-items="dropItems"
      :class="{ visible: mobileTree }"
      :focus="selected"
      :index="index"
      :signals="data.signals"
      @pick="pick"
    >
      <template #tools v-if="!graph">
        <div class="group-tools">
          <button class="text" @click="organize('create')"><Plus />新建组合</button>
          <button v-if="members.length" class="text" @click="organize('move', members, null)">
            移动 {{ members.length }} 项
          </button>
          <button v-if="members.length" class="text" @click="members = []">清空</button>
        </div>
      </template>
    </EntityTree>
    <div class="workspace">
      <ModelTabs @sidebar="mobileTree = true" />
      <div v-if="folder" class="pad">
        <div class="crumb">{{ index.label(selected, true) }}</div>
        <section class="card">
          <div class="bar">
            <h1>{{ folder.name }}</h1>
            <small>组合</small>
          </div>
          <div class="group-tools" v-if="!graph">
            <button class="btn primary" v-if="index.types.size" @click="panel = 'new'">
              新建实例
            </button>
            <button class="btn" v-else @click="router.push('/types')">新建实体类型</button>
            <button class="btn" @click="organize('create', [])">新建子组合</button>
            <button class="btn" @click="organize('edit')">编辑组合</button>
            <button class="btn" @click="organize('move', [selected], null)">移动组合</button>
            <button class="btn remove" @click="organize('dissolve')">解散组合</button>
          </div>
          <p class="group-tools">
            {{
              graph
                ? '请选择实例查看业务关系。'
                : folder.description || '将实例拖入组合，或勾选多项后移动。'
            }}
          </p>
          <table>
            <tbody>
              <tr v-for="n in index.children.get(selected)" :key="n.node_id">
                <td>
                  <button class="text" @click="pick(n.node_id)">
                    {{ index.shortLabel(n.node_id) }}
                  </button>
                </td>
                <td>{{ index.types.get(n.type_id)?.name ?? '组合' }}</td>
              </tr>
            </tbody>
          </table>
        </section>
      </div>
      <section v-else-if="panel === 'edit' && !focus" class="welcome">
        <h1>正在编辑的实例已被删除</h1>
        <p>关闭编辑面板后将更新所选实例。</p>
      </section>
      <section v-else-if="!focus || !type" class="welcome">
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
                <h1>{{ focus.name }}</h1>
                <button
                  class="text"
                  @click="router.push({ name: 'types', query: { id: type.type_id } })"
                >
                  {{ type.name }} · 查看类型
                </button>
              </div>
            </div>
            <div>
              <small>所属组合</small>
              <button class="text" v-if="focus.group_id" @click="pick(focus.group_id)">
                {{ index.groups.get(focus.group_id)?.name }}
              </button>
              <strong v-else>根实例</strong>
            </div>
            <div>
              <small>关联测点</small><strong>{{ measurements.length }}</strong>
            </div>
            <div>
              <small>时序数据</small><strong>{{ signal ? '有' : '无' }}</strong>
            </div>
          </section>
          <div class="meta-row" v-if="!graph">
            <button
              v-if="signal || measurements.length"
              class="text"
              @click="router.push({ name: 'live', query: { id: selected } })"
            >
              <Activity />实时监控
            </button>
            <button class="text" @click="addMeasurement"><Plus />新建关联测点</button>
            <TechnicalInfo :fields="{ '实例 ID': focus.node_id, '类型 ID': focus.type_id }" />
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
          <div v-if="!graph" class="pair" :class="{ split: measurements.length }">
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
            <section class="card" v-if="measurements.length">
              <div class="bar">
                <h2>
                  关联测点 <b>{{ measurements.length }}</b>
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
                  <tr v-for="n in measurements" :key="n.node_id">
                    <td>
                      <button class="text" @click="pick(n.node_id)">
                        {{ index.shortLabel(n.node_id) }}
                      </button>
                    </td>
                    <td>{{ index.types.get(n.type_id)?.name }}</td>
                  </tr>
                </tbody>
              </table>
            </section>
          </div>
          <RelationGraph v-if="graph" :focus="focus" :index="index" @pick="pick" @edit="open" />
          <DirectRelations
            v-else
            :index="index"
            :direct="direct"
            :selected="selected"
            @graph="graph = true"
            @pick="pick"
            @edit="open"
          />
          <SignalSnapshot
            v-if="!graph && signal"
            :signal="signal"
            :reading="reading"
            @sample="panel = 'sample'"
          />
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
              关联测点 <strong>{{ measurements.length }}</strong>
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

    <Panel
      v-if="form"
      :title="actions[form.action]"
      :action="actions[form.action]"
      :busy="busy"
      :error="groupError"
      :danger="form.action === 'dissolve'"
      @submit="submitGroup"
      @close="form = undefined"
    >
      <template v-if="form.action === 'create' || form.action === 'edit'">
        <label>组合名称<input v-model.trim="form.name" required maxlength="120" /></label>
        <label>描述<input v-model="form.description" /></label>
      </template>
      <label v-if="form.action === 'create' || form.action === 'move'"
        >上级组合
        <select v-model="form.parent_group_id">
          <option :value="null">无 · 根目录</option>
          <option
            v-for="g in index.groups.values()"
            :key="g.group_id"
            :value="g.group_id"
            :disabled="
              index.path(index.rows.get(g.group_id)!).some((n) => form?.members.includes(n.node_id))
            "
          >
            {{ index.label(g.group_id, true) }}
          </option>
        </select>
      </label>
      <p v-if="form.action === 'dissolve'">
        解散「{{ folder?.name }}」后，直接成员和子组合将移至上一级。所有实例、关系和历史均保留。
      </p>
      <p v-if="form.members.length">移动 {{ form.members.length }} 项</p>
      <div v-for="key in form.members" :key="key">{{ index.label(key, true) }}</div>
    </Panel>
    <NodePanel
      :measure="measure"
      :group-id="folder?.group_id"
      v-if="panel"
      :mode="panel"
      :preset="preset"
      :focus="focus"
      @close="closePanel"
      @done="done"
    />
  </main>
</template>

<style scoped>
.group-tools {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
}
</style>
