<script setup lang="ts">
import { computed } from 'vue'
import { Box, ArrowRight, ArrowLeft, Pencil } from 'lucide-vue-next'
import { layout, neighborhood, type Entity, type Index, type Edge } from './model.ts'
const props = defineProps<{ index: Index; focus: Entity }>()
defineEmits<{ pick: [id: string]; edit: [edge: Edge] }>()
const graph = computed(() => layout(neighborhood(props.index, props.focus)))
const links = computed(() => graph.value.rows)
const height = computed(() => graph.value.height)
</script>

<template>
  <section class="card">
    <div class="bar">
      <h2>
        局部拓扑 <b>{{ links.length }}</b>
      </h2>
      <small>虚线为归属，点击实线上的关系名称可编辑</small>
    </div>
    <div class="canvas" v-if="links.length">
      <div class="network" :style="{ height: height + 'px' }">
        <div class="vertex center-node"><Box />{{ focus.name }}</div>
        <svg class="wires" :viewBox="'0 0 1000 ' + height" preserveAspectRatio="none" aria-hidden="true">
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
            :title="link.peer.name + ' · ' + link.peer.node_id"
          >
            <span>{{ link.peer.name }}</span
            ><small>{{ index.types.get(link.peer.type_id)?.name }}</small>
          </button>
        </div>
      </div>
    </div>
    <p v-else class="empty">当前实例没有相邻实体。</p>
  </section>
</template>
