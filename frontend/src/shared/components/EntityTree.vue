<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, Search, Activity, X, ChevronsDownUp } from 'lucide-vue-next'
import type { Index } from '../model'
import { treeRows, toggleGroup } from '../entityTree'
import EntityLabel from './EntityLabel.vue'
const props = defineProps<{
  index: Index
  focus: string
  signals: Record<string, unknown>
  candidates?: string[]
  organize?: boolean
  compare?: boolean
}>()
const emit = defineEmits<{
  dropItems: [members: string[], target: string]
  pick: [id: string]
  locate: [id: string]
}>()
const members = defineModel<string[]>('members', { default: () => [] })
const dragging = ref<string[]>([])
function drag(id: string) {
  dragging.value = members.value.includes(id) ? members.value : [id]
}
function drop(target: string) {
  if (dragging.value.length && !dragging.value.includes(target))
    emit('dropItems', dragging.value, target)
  dragging.value = []
}
const checked = defineModel<string[]>('checked', { default: () => [] })
const query = ref(''),
  folded = ref(new Set<string>())
const selected = computed(() => new Set(checked.value))
const rows = computed(() =>
  treeRows(props.index, props.candidates, query.value, folded.value, props.compare),
)
const counts = computed(() =>
  !props.compare
    ? []
    : rows.value.map((r) => r.ids.reduce((s, k) => s + Number(selected.value.has(k)), 0)),
)
watch(
  () => props.focus,
  (id) => {
    // 勾选整组会改变当前曲线，但不应展开分支并推走下一行。
    if (props.compare) return
    const node = props.index.rows.get(id)
    if (node) for (const n of props.index.path(node)) folded.value.delete(n.node_id)
  },
)
function toggle(id: string) {
  if (folded.value.has(id)) folded.value.delete(id)
  else folded.value.add(id)
}
function pick(row: (typeof rows.value)[number]) {
  const id = row.n.node_id
  if (!props.compare) return emit('pick', id)
  if (
    !row.self &&
    props.index.measurements.has(id) &&
    (row.ids.length > 1 || !row.ids.includes(id))
  ) {
    checked.value = toggleGroup(checked.value, row.ids)
    return
  }
  if (row.count) {
    if (!query.value.trim()) toggle(id)
    return
  }
  if (!selected.value.has(id)) checked.value = [...checked.value, id]
  emit('locate', id)
}
</script>
<template>
  <aside class="tree">
    <div class="bar">
      <slot name="header"><strong>实体浏览器</strong></slot>
      <button
        class="text"
        :disabled="!!query.trim()"
        @click="folded = folded.size ? new Set() : new Set(index.rows.keys())"
      >
        <ChevronsDownUp />{{ folded.size ? '展开' : '收起' }}
      </button>
    </div>
    <div class="search">
      <Search /><input v-model="query" aria-label="搜索实体或测点" placeholder="搜索实体或测点" />
      <button v-if="query" aria-label="清空搜索" @click="query = ''"><X /></button>
    </div>
    <small v-if="compare && query.trim()" class="notice">仅勾选或取消匹配的测点</small>
    <slot name="tools" />
    <nav aria-label="实体树">
      <div
        v-for="(row, i) in rows"
        :key="(row.self ? 'self:' : 'node:') + row.n.node_id"
        class="branch"
        :draggable="organize"
        @dragstart="drag(row.n.node_id)"
        @dragend="dragging = []"
        @dragover.prevent
        @drop.prevent="drop(row.n.node_id)"
        :class="{ picked: row.n.node_id === focus && (!compare || !row.count) }"
        :style="{ paddingLeft: 4 + row.depth * 13 + 'px' }"
      >
        <button
          v-if="row.count"
          class="fold"
          :aria-label="(row.open ? '收起' : '展开') + row.n.name"
          :aria-expanded="row.open"
          :disabled="!!query.trim()"
          @click="toggle(row.n.node_id)"
        >
          <ChevronDown v-if="row.open" /><ChevronRight v-else />
        </button>
        <span v-else class="fold" />
        <input
          v-if="organize"
          type="checkbox"
          v-model="members"
          :value="row.n.node_id"
          :aria-label="'选择' + row.n.name"
        />
        <input
          v-if="compare"
          type="checkbox"
          :aria-label="index.shortLabel(row.n.node_id) + (row.self ? '本体读数' : '')"
          :disabled="!row.ids.length"
          :checked="!!row.ids.length && counts[i] === row.ids.length"
          :indeterminate="counts[i] > 0 && counts[i] < row.ids.length"
          @change="checked = toggleGroup(checked, row.ids)"
        />
        <button
          class="entry"
          :aria-current="row.n.node_id === focus && (!compare || !row.count)"
          :title="index.label(row.n.node_id, true)"
          :disabled="
            (!!candidates && !row.ids.length) || (compare && !!row.count && !!query.trim())
          "
          @click="pick(row)"
        >
          <strong v-if="index.groups.has(row.n.node_id)" style="color: var(--teal)">组</strong>
          <small v-else-if="!row.self && candidates && index.measurements.has(row.n.node_id)"
            >关联</small
          >
          <Activity v-if="!compare && Object.hasOwn(signals, row.n.node_id)" />
          <span v-if="row.self">本体读数</span>
          <EntityLabel v-else :index="index" :id="row.n.node_id" compact />
          <small
            v-if="row.count || (candidates && !row.self && index.measurements.has(row.n.node_id))"
            >{{ compare ? counts[i] + '/' : ''
            }}{{ candidates ? row.ids.length : row.count }}</small
          >
        </button>
      </div>
      <p v-if="!rows.length" class="empty">未找到匹配的实体</p>
      <slot />
    </nav>
    <div class="tree-foot">
      <slot name="footer"
        >{{ index.groups.size }} 组合 · {{ index.nodes.size }} 实体　·　{{
          Object.keys(signals).length
        }}
        个测点</slot
      >
    </div>
  </aside>
</template>
<style scoped>
.branch {
  min-width: 0;
  gap: 2px;
}
.entry {
  min-width: 0;
  gap: 4px;
}
.entry span {
  overflow-wrap: anywhere;
}
.entry small,
.entry svg,
.branch input {
  flex: none;
}
.notice {
  margin: 0 14px 8px;
  color: var(--teal);
}
.bar {
  gap: 4px;
  flex-wrap: wrap;
}
.bar button svg {
  width: 14px;
}
</style>
