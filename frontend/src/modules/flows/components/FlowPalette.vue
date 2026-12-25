<script setup lang="ts">
import { computed, ref } from 'vue'
import { Search, X, GripVertical, Plus } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { defaultSpec, origins, specLabel } from '../../../shared/dataSpec'
import { categories, color, displayVersion, operations, type Item } from '../graph'
import { icons } from '../icons'
import type { Algorithm } from '../types'

const props = defineProps<{ models: Algorithm[] }>()
const emit = defineEmits<{ add: [item: Item]; drag: [item?: Item]; hide: [] }>()
const twin = useTwin()
const tab = ref<'signal' | 'op' | 'model'>('op')
const tabs = { op: '算子', signal: '测点', model: '算法' } as const
const search = ref('')
const query = computed(() => search.value.trim().toLowerCase())
function match(...values: string[]) {
  return values.join(' ').toLowerCase().includes(query.value)
}
const limit = ref(75)
const sources = computed(() =>
  Object.entries(twin.data!.signals)
    .filter(
      ([id, s]) =>
        s.value_type !== 'waveform' && match(id, twin.index!.label(id, true), s.source_id, s.unit),
    )
    .map(([id, s]) => ({
      id,
      s,
      title: twin.index!.label(id, true),
      spec: specLabel(defaultSpec(s)),
    })),
)
const sections = computed(() =>
  categories
    .map((c) => ({ ...c, ops: c.ops.filter((op) => match(op, operations[op])) }))
    .filter((c) => c.ops.length),
)
const models = computed(() => props.models.filter((a) => match(a.id, a.name, a.version)))
function drag(e: DragEvent, item: Item) {
  // 只共享当前页面的候选对象，忽略外部拖入的文本、链接和文件。
  if (!e.dataTransfer) return
  e.dataTransfer.effectAllowed = 'copy'
  e.dataTransfer.setData('application/x-twincore-node', item.op)
  emit('drag', item)
}
function chooseTab(id: keyof typeof tabs) {
  tab.value = id
  search.value = ''
  limit.value = 75
}
</script>
<template>
  <div class="palette">
    <div class="flow-line">
      <h3>添加节点</h3>
      <span class="spacer" />
      <button title="收起节点库" aria-label="收起节点库" class="icon-btn" @click="emit('hide')">
        <X />
      </button>
    </div>
    <div class="toggles">
      <button
        v-for="(name, id) in tabs"
        :key="id"
        :aria-pressed="tab === id"
        @click="chooseTab(id)"
      >
        {{ name }}
      </button>
    </div>
    <label class="search"
      ><Search /><input
        v-model="search"
        :placeholder="'查找' + tabs[tab]"
        :aria-label="'查找' + tabs[tab]"
        @input="limit = 75"
    /></label>
    <div class="scroll" @dragend="emit('drag')">
      <template v-if="tab === 'op'">
        <div v-for="group in sections" :key="group.title" class="palette-section">
          <small>{{ group.title }}</small>
          <button
            v-for="op in group.ops"
            :key="op"
            class="palette-row"
            draggable="true"
            :aria-label="'添加' + operations[op]"
            :style="{ '--accent': color(op) }"
            @click="emit('add', { op })"
            @dragstart="drag($event, { op })"
          >
            <span><component :is="icons[op]" /></span>{{ operations[op] }}<GripVertical />
          </button>
        </div>
        <small v-if="!sections.length">未找到匹配算子</small>
      </template>
      <template v-else-if="tab === 'signal'">
        <small>可用测点 · {{ sources.length }}</small>
        <button
          v-for="{ id, s, title, spec } in sources.slice(0, limit)"
          :key="id"
          :title="title + ' · ' + id"
          class="flow-choice"
          draggable="true"
          @click="emit('add', { op: 'signal', signal: id })"
          @dragstart="drag($event, { op: 'signal', signal: id })"
        >
          <strong>{{ title }}</strong>
          <small :class="{ truth: s.origin === 'truth' }"
            >{{ s.origin ? origins[s.origin] + ' · ' : '' }}{{ spec }}</small
          >
        </button>
        <button v-if="sources.length > limit" class="text" @click="limit += 75">查看更多</button>
        <small v-if="!sources.length">暂无匹配测点</small>
      </template>
      <template v-else>
        <button
          v-for="model in models"
          :key="model.id + '/' + model.version"
          draggable="true"
          class="flow-choice"
          @click="emit('add', { op: 'model', model })"
          @dragstart="drag($event, { op: 'model', model })"
        >
          <strong>{{ model.name }} · {{ displayVersion(model.version) }}</strong
          ><small>{{ model.id }}</small>
        </button>
        <RouterLink :to="{ name: 'algorithms' }" class="text"><Plus />管理算法版本</RouterLink>
      </template>
    </div>
    <small class="tip">拖到画布，或单击添加</small>
  </div>
</template>
<style scoped>
.palette {
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: white;
  height: 100%;
  border-right: 1px solid var(--line);
  padding-top: 8px;
  font-size: 13px;
}
.palette .flow-line {
  padding: 0 9px 5px 14px;
}
.palette .toggles {
  width: auto;
  margin: 1px 11px;
}
.palette .toggles button {
  flex: 1;
  padding: 5px 3px;
}
.palette .search {
  margin: 8px 11px;
  height: 33px;
}
.palette .search input {
  min-width: 0;
}
.palette .scroll {
  flex: 1;
  padding: 0 8px 12px;
}
.palette .scroll > small,
.palette-section small {
  display: block;
  padding: 7px;
  font-size: 12px;
}
.palette-row {
  display: flex;
  width: 100%;
  margin-bottom: 2px;
  padding: 5px 7px;
  justify-content: start;
  border-radius: 5px;
  gap: 9px;
  cursor: grab;
}
.palette-row span {
  border-radius: 5px;
  color: var(--accent);
  background: color-mix(in srgb, var(--accent), white 90%);
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
}
.palette-row:hover {
  background: var(--faint);
}
.palette-row > svg {
  margin-left: auto;
  color: #a3b3bc;
}
.palette .flow-choice {
  padding: 8px;
  cursor: grab;
  width: 100%;
  margin: 0;
}
.palette .flow-choice strong {
  font-size: 13px;
}
.truth {
  color: var(--amber);
}
.tip {
  border-top: 1px solid var(--line);
  padding: 8px 12px;
  font-size: 12px;
}
.text {
  padding: 8px 0 0 8px;
}
</style>
