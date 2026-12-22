<script setup lang="ts">
import { computed, ref } from 'vue'
import { Box, ArrowRight, ArrowLeft, Pencil } from 'lucide-vue-next'
import { layout, neighborhood, type Entity, type Index, type Edge } from '../../../shared/model.ts'
const props = defineProps<{ index: Index; focus: Entity }>()
defineEmits<{ pick: [id: string]; edit: [edge: Edge] }>()
const graph = computed(() => layout(neighborhood(props.index, props.focus)))
const links = computed(() => graph.value.rows)
const height = computed(() => graph.value.height)
const preferTable = ref<boolean>()
const tableMode = computed(() => preferTable.value ?? links.value.length > 6)
</script>

<template>
  <section class="card">
    <div class="bar">
      <h2>
        局部拓扑 <b>{{ links.length }}</b>
      </h2>
      <small v-if="!tableMode">虚线为归属，点击实线上的关系名称可编辑</small>
      <button v-if="links.length" class="text" @click="preferTable = !tableMode">
        {{ tableMode ? '查看图形' : '查看列表' }}
      </button>
    </div>
    <div v-if="links.length && tableMode" class="scroll">
      <table>
        <thead>
          <tr>
            <th>当前实例</th>
            <th>关系</th>
            <th>方向</th>
            <th>相邻实体</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="link in links" :key="link.edge?.relation_id ?? 'tree:' + link.peer.node_id">
            <td>{{ focus.name }}</td>
            <td>
              <button v-if="link.edge" class="text" @click="$emit('edit', link.edge)">
                {{ link.label }}<Pencil />
              </button>
              <span v-else>包含（归属）</span>
            </td>
            <td>{{ link.direction === 'in' ? '←' : link.direction === 'out' ? '→' : '无向' }}</td>
            <td>
              <button
                class="text"
                :title="link.peer.node_id"
                @click="$emit('pick', link.peer.node_id)"
              >
                {{ index.label(link.peer.node_id) }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="canvas" v-else-if="links.length">
      <div class="network" :style="{ height: height + 'px' }">
        <div class="vertex center-node"><Box />{{ focus.name }}</div>
        <svg
          class="wires"
          :viewBox="'0 0 1000 ' + height"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <path
            v-for="(link, i) in links"
            :key="i"
            :stroke-dasharray="link.edge ? undefined : '6 6'"
            :d="
              'M245 ' +
              height / 2 +
              ' C380 ' +
              height / 2 +
              ' 350 ' +
              link.y +
              ' 475 ' +
              link.y +
              ' H680 Q715 ' +
              link.y +
              ' 755 ' +
              link.center
            "
          />
        </svg>
        <div
          v-for="link in links"
          :key="link.edge?.relation_id ?? 'tree:' + link.peer.node_id"
          class="graph-row"
          :style="{ top: link.y + 'px' }"
        >
          <component
            :is="link.direction === 'in' ? ArrowLeft : ArrowRight"
            v-if="link.direction !== 'both'"
            class="flow-arrow"
          />
          <button
            v-if="link.edge"
            class="edge-label"
            @click="$emit('edit', link.edge)"
            :title="'编辑 ' + link.label"
          >
            <span>{{ link.label }}</span
            ><Pencil />
          </button>
          <span v-else class="edge-label muted">包含</span>
          <button
            v-if="link.first"
            :style="{ top: link.center - link.y + 'px' }"
            class="vertex"
            @click="$emit('pick', link.peer.node_id)"
            :title="index.label(link.peer.node_id, true)"
          >
            <span>{{ index.label(link.peer.node_id) }}</span
            ><small>{{ index.types.get(link.peer.type_id)?.name }}</small>
          </button>
        </div>
      </div>
    </div>
    <p v-else class="empty">当前实例没有相邻实体。</p>
  </section>
</template>
