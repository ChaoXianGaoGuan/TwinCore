<script setup lang="ts">
import { Network, Pencil, Plus } from 'lucide-vue-next'
import { useRouter } from 'vue-router'
import type { Edge, Index } from '../../../shared/model'

defineProps<{ index: Index; direct: Edge[]; selected: string }>()
const emit = defineEmits<{ graph: []; pick: [id: string]; edit: [edge?: Edge, remove?: boolean] }>()
const router = useRouter()
</script>

<template>
  <section class="card">
    <div class="bar">
      <h2>
        直接关系 <b>{{ direct.length }}</b>
      </h2>
      <button class="btn" @click="emit('graph')"><Network />关系图</button>
      <button class="btn primary" @click="emit('edit')"><Plus />新增关系</button>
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
              <button
                :class="{ text: e.source_id !== selected }"
                @click="emit('pick', e.source_id)"
              >
                {{ index.label(e.source_id) }}
              </button>
            </td>
            <td>{{ index.kinds.get(e.relation_type_id)?.directed ? '→ 有向' : '— 无向' }}</td>
            <td>
              <button
                :class="{ text: e.target_id !== selected }"
                @click="emit('pick', e.target_id)"
              >
                {{ index.label(e.target_id) }}
              </button>
            </td>
            <td>
              <div class="ops">
                <button class="text" @click="emit('edit', e)"><Pencil />编辑</button>
                <button class="remove" @click="emit('edit', e, true)">解除</button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="empty" v-else>
      {{
        index.kinds.size ? '暂无直接关系，可新增关系连接实例。' : '请先在「关系类型」中定义关系。'
      }}
    </p>
  </section>
</template>
