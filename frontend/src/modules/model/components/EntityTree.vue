<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, Search, Activity, X, ChevronsDownUp } from 'lucide-vue-next'
import type { Entity, Index } from '../../../shared/model.ts'
const props = defineProps<{ index: Index; focus: Entity; signals: Record<string, unknown> }>()
defineEmits<{ pick: [id: string] }>()
const query = ref('')
const folded = ref(new Set<string>())
watch(
  () => props.focus.node_id,
  () => {
    for (const p of props.index.path(props.focus).slice(0, -1)) folded.value.delete(p.node_id)
  },
)
const rows = computed(() => {
  const { children, nodes, types } = props.index
  const key = query.value.trim().toLowerCase()
  const visible = new Set<string>()
  if (key)
    for (const n of nodes.values()) {
      if (![n.name, n.node_id, types.get(n.type_id)?.name].some((v) => v?.toLowerCase().includes(key)))
        continue
      let cur: Entity | undefined = n
      while (cur && !visible.has(cur.node_id)) {
        visible.add(cur.node_id)
        cur = cur.parent_id === null ? undefined : nodes.get(cur.parent_id)
      }
    }
  const result = []
  const stack = (children.get(null) ?? []).map((n) => ({ n, depth: 0 })).reverse()
  while (stack.length) {
    const { n, depth } = stack.pop()!
    if (key && !visible.has(n.node_id)) continue
    const sub = children.get(n.node_id) ?? []
    const open = !!key || !folded.value.has(n.node_id)
    result.push({ n, depth, count: sub.length, open })
    if (open) for (let i = sub.length - 1; i >= 0; i--) stack.push({ n: sub[i], depth: depth + 1 })
  }
  return result
})
function toggle(id: string) {
  if (folded.value.has(id)) folded.value.delete(id)
  else folded.value.add(id)
}
</script>

<template>
  <aside class="tree">
    <div class="bar">
      <strong>实体浏览器</strong>
      <button
        class="text"
        :disabled="!!query"
        @click="folded = folded.size ? new Set() : new Set([...index.nodes.keys()])"
      >
        <ChevronsDownUp />{{ folded.size ? '展开' : '收起' }}
      </button>
    </div>
    <div class="search">
      <Search /><input v-model="query" aria-label="搜索实体或测点" placeholder="搜索实体或测点" />
      <button v-if="query" aria-label="清空搜索" @click="query = ''"><X /></button>
    </div>
    <nav aria-label="实体树">
      <div
        v-for="{ n, depth, count, open } in rows"
        :key="n.node_id"
        class="branch"
        :class="{ picked: n.node_id === focus.node_id }"
        :style="{ paddingLeft: 6 + depth * 15 + 'px' }"
      >
        <button
          v-if="count"
          class="fold"
          :aria-label="(open ? '收起' : '展开') + n.name"
          :aria-expanded="open"
          :disabled="!!query"
          @click="toggle(n.node_id)"
        >
          <ChevronDown v-if="open" /><ChevronRight v-else />
        </button>
        <span v-else class="fold" />
        <button
          class="entry"
          :title="n.name + ' · ' + n.node_id"
          :aria-current="n.node_id === focus.node_id"
          @click="$emit('pick', n.node_id)"
        >
          <Activity v-if="Object.hasOwn(signals, n.node_id)" /><span>{{ n.name }}</span
          ><small v-if="count">{{ count }}</small>
        </button>
      </div>
      <p v-if="!rows.length" class="empty">未找到匹配的实体</p>
    </nav>
    <div class="tree-foot">
      {{ index.nodes.size }} 个实体　·　{{ Object.keys(signals).length }} 个测点
    </div>
  </aside>
</template>
