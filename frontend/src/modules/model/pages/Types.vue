<script setup lang="ts">
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Plus, Search, Layers, Network, Copy, Pencil } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { formats, policies, type EdgeDraft, type Edge } from '../../../shared/model'
import ModelTabs from '../components/ModelTabs.vue'
import SchemaEditor from '../components/SchemaEditor.vue'
import RelationEditor from '../components/RelationEditor.vue'
const props = defineProps<{ relation: boolean }>()
const twin = useTwin(),
  router = useRouter(),
  route = useRoute()
const index = computed(() => twin.index!)
const query = ref(''),
  mobile = ref(false)
const mode = ref<'new' | 'edit' | 'copy' | 'delete'>()
const title = computed(() => (props.relation ? '关系类型' : '实体类型'))
const list = computed(() =>
  props.relation
    ? [...index.value.kinds.values()].map((k) => ({ id: k.relation_type_id, name: k.name }))
    : [...index.value.types.values()].map((t) => ({ id: t.type_id, name: t.name })),
)
const counts = computed(() => {
  const map = new Map<string, number>()
  const ids = props.relation
    ? index.value.edges.map((e) => e.relation_type_id)
    : twin.data!.nodes.map((n) => n.type_id)
  for (const id of ids) map.set(id, (map.get(id) ?? 0) + 1)
  return map
})
const filtered = computed(() =>
  list.value.filter((t) =>
    (t.name + ' ' + t.id).toLowerCase().includes(query.value.trim().toLowerCase()),
  ),
)
const active = computed(() => list.value.find((v) => v.id === route.query.id) ?? list.value[0])
const current = computed(() => active.value?.id)
const entity = computed(() =>
  !props.relation && current.value ? index.value.types.get(current.value) : null,
)
const kind = computed(() =>
  props.relation && current.value ? index.value.kinds.get(current.value) : null,
)
const members = computed(() => twin.data!.nodes.filter((n) => n.type_id === current.value))
const edges = computed(() => index.value.edges.filter((e) => e.relation_type_id === current.value))
function names(ids: string[]) {
  return ids.map((id) => index.value.types.get(id)?.name).join('、') || '不限'
}
function pick(id: string) {
  mode.value = undefined
  mobile.value = false
  router.push({ name: route.name!, query: id ? { id } : {} })
}
function instance(id: string) {
  router.push({ name: 'instances', query: { id } })
}
const editing = ref<{ edge: Edge; remove: boolean }>()
const error = ref('')
function open(edge: Edge, remove = false) {
  error.value = ''
  editing.value = { edge, remove }
}
async function submit(edge: EdgeDraft) {
  const edit = editing.value!
  try {
    await twin.save(edge, edit.edge, edit.remove, twin.data!.model_id)
    editing.value = undefined
    twin.tell(edit.remove ? '关系已解除' : '关系已保存')
  } catch (e) {
    error.value = (e as Error).message
  }
}
watch(
  () => route.fullPath,
  () => {
    mode.value = undefined
    editing.value = undefined
    query.value = ''
    mobile.value = false
  },
)
</script>
<template>
  <main>
    <div v-if="mobile" class="shade" @click="mobile = false" />
    <aside class="tree" :class="{ visible: mobile }">
      <div class="bar">
        <strong>{{ title }}</strong
        ><button class="btn primary" @click="mode = 'new'"><Plus />新建</button>
      </div>
      <div class="search"><Search /><input v-model="query" :placeholder="'搜索' + title" /></div>
      <nav :aria-label="title">
        <button
          v-for="item in filtered"
          :key="item.id"
          class="type-choice"
          :class="{ picked: current === item.id }"
          @click="pick(item.id)"
          :title="item.id"
        >
          <component :is="relation ? Network : Layers" />{{ item.name
          }}<small>{{ counts.get(item.id) ?? 0 }}</small>
        </button>
        <p class="empty" v-if="!filtered.length">{{ query ? '无匹配项' : '暂无' + title }}</p>
      </nav>
      <div class="tree-foot">{{ list.length }} 种{{ title }}</div>
    </aside>
    <div class="workspace">
      <ModelTabs @sidebar="mobile = true" />
      <div v-if="active" class="pad" :key="current">
        <div class="type-heading">
          <div class="identity">
            <span class="tile"><component :is="relation ? Network : Layers" /></span>
            <div>
              <h1>{{ active.name }}</h1>
              <TechnicalInfo :fields="{ '类型 ID': active.id }" />
            </div>
          </div>
          <div class="spacer" />
          <button class="btn" @click="mode = 'copy'"><Copy />复制类型</button>
          <button class="btn primary" @click="mode = 'edit'"><Pencil />编辑类型</button>
          <button class="btn remove" @click="mode = 'delete'">删除</button>
        </div>
        <template v-if="entity">
          <section class="card">
            <div class="bar">
              <h2>
                属性定义 <b>{{ entity.properties.length }}</b>
              </h2>
              <button class="text" @click="mode = 'edit'">管理属性</button>
            </div>
            <div class="scroll" v-if="entity.properties.length">
              <table>
                <thead>
                  <tr>
                    <th>属性名称</th>
                    <th>数据类型</th>
                    <th>单位 / 选项</th>
                    <th>必填</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="p in entity.properties" :key="p.property_id">
                    <td :title="p.property_id">{{ p.name }}</td>
                    <td>{{ formats[p.value_type] }}</td>
                    <td>{{ p.unit || p.choices.join('、') || '—' }}</td>
                    <td>{{ p.required ? '是' : '否' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="empty">暂无静态属性</p>
          </section>
          <section class="card">
            <div class="bar"><h2>能力策略与归属</h2></div>
            <dl>
              <dt>时序数据</dt>
              <dd>{{ policies[entity.capabilities.timeseries_signal] }}</dd>
              <dt>连接状态</dt>
              <dd>{{ policies[entity.capabilities.connection_status] }}</dd>
              <dt>允许的下级</dt>
              <dd>
                {{
                  entity.allowed_children === null
                    ? '不限'
                    : entity.allowed_children.length
                      ? names(entity.allowed_children)
                      : '不允许下级'
                }}
              </dd>
              <dt>类型描述</dt>
              <dd>{{ entity.description || '—' }}</dd>
            </dl>
          </section>
          <section class="card">
            <div class="bar">
              <h2>
                使用该类型的实例 <b>{{ members.length }}</b>
              </h2>
              <button
                class="text"
                @click="router.push({ name: 'instances', query: { create: entity.type_id } })"
              >
                新建实例
              </button>
            </div>
            <table v-if="members.length">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>所属实体</th>
                  <th>时序数据</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="n in members" :key="n.node_id">
                  <td>
                    <button class="text" @click="instance(n.node_id)">
                      {{ index.label(n.node_id) }}
                    </button>
                  </td>
                  <td>{{ n.parent_id ? index.nodes.get(n.parent_id)?.name : '根实例' }}</td>
                  <td>{{ Object.hasOwn(twin.data!.signals, n.node_id) ? '有' : '无' }}</td>
                </tr>
              </tbody>
            </table>
            <p v-else class="empty">暂无实例</p>
          </section>
        </template>
        <template v-if="kind">
          <section class="card">
            <div class="bar"><h2>关系约束</h2></div>
            <dl>
              <dt>方向性</dt>
              <dd>{{ kind.directed ? '有向' : '无向 · 两端可互换' }}</dd>
              <dt>反向名称</dt>
              <dd>{{ kind.inverse_name || '—' }}</dd>
              <dt>允许的起点类型</dt>
              <dd>{{ names(kind.source_types) }}</dd>
              <dt>允许的终点类型</dt>
              <dd>{{ names(kind.target_types) }}</dd>
            </dl>
          </section>
          <section class="card">
            <div class="bar">
              <h2>
                实例关系 <b>{{ edges.length }}</b>
              </h2>
            </div>
            <div v-if="edges.length" class="scroll">
              <table class="type-edges">
                <thead>
                  <tr>
                    <th>起点 / 实体 A</th>
                    <th>终点 / 实体 B</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="e in edges" :key="e.relation_id">
                    <td>
                      <button class="text" @click="instance(e.source_id)">
                        {{ index.nodes.get(e.source_id)?.name }}
                      </button>
                    </td>
                    <td>
                      <button class="text" @click="instance(e.target_id)">
                        {{ index.nodes.get(e.target_id)?.name }}
                      </button>
                    </td>
                    <td>
                      <div class="ops">
                        <button class="text" @click="open(e)">编辑</button
                        ><button class="remove" @click="open(e, true)">解除</button>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="empty">暂无关系，在实例管理或关系图中选择实体后新增。</p>
          </section>
        </template>
      </div>
      <section v-else class="welcome">
        <div class="tile"><component :is="relation ? Network : Layers" /></div>
        <h1>创建第一个{{ title }}</h1>
        <p>
          {{
            relation
              ? '定义业务关系的方向和两端允许的实体类型。'
              : '为实例定义属性、能力和下级类型。'
          }}
        </p>
        <button class="btn primary" @click="mode = 'new'">新建{{ title }}</button>
      </section>
    </div>
    <SchemaEditor
      v-if="mode"
      :mode="mode"
      :relation="relation"
      :id="current"
      @close="mode = undefined"
      @done="pick"
    />
    <RelationEditor
      v-if="editing && index.nodes.has(editing.edge.source_id)"
      :focus="index.nodes.get(editing.edge.source_id)!"
      :original="editing.edge"
      :remove="editing.remove"
      :index="index"
      :busy="twin.busy"
      :error="error"
      @close="editing = undefined"
      @submit="submit"
    />
  </main>
</template>
