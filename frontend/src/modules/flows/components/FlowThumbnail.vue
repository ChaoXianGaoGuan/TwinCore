<script setup lang="ts">
import { computed } from 'vue'
import { anchor, bounds, color, wirePath, nodeView, NODE_WIDTH } from '../graph'
import type { Algorithm, Pipeline } from '../types'

const props = defineProps<{ pipe: Pipeline; models: Algorithm[] }>()
const views = computed(() => props.pipe.nodes.map((n) => nodeView(n, props.models)))
const viewport = computed(() => {
  const { x, y, width, height } = bounds(views.value)
  return [x - 38, y - 38, width + 76, height + 76].join(' ')
})
const lines = computed(() => {
  const map = new Map(views.value.map((v) => [v.n.id, v]))
  return views.value.flatMap((to) =>
    Object.entries(to.n.inputs).flatMap(([port, link]) => {
      const source = map.get(link.node)
      return source
        ? [wirePath(anchor(source, link.port), anchor(to, port, true), views.value)]
        : []
    }),
  )
})
</script>
<template>
  <div class="thumbnail">
    <svg v-if="views.length" :viewBox="viewport" role="img" :aria-label="pipe.name + ' 的节点图'">
      <path v-for="(d, i) in lines" :key="i" :d="d" fill="none" stroke="#91abba" stroke-width="6" />
      <g
        v-for="v in views"
        :key="v.n.id"
        :transform="'translate(' + v.n.x + ' ' + v.n.y + ')'"
        :color="color(v.n.op)"
      >
        <rect
          :width="NODE_WIDTH"
          :height="v.height"
          rx="14"
          stroke="currentColor"
          stroke-width="4"
          fill="white"
        />
        <rect x="17" y="18" rx="9" width="33" height="33" fill="currentColor" />
        <rect x="66" y="20" rx="4" width="91" height="10" fill="#698193" />
        <rect x="66" y="41" rx="4" width="59" height="8" fill="#b3c5d1" />
        <circle
          v-for="(port, i) of v.left"
          :key="'l' + port"
          cx="0"
          :cy="64 + i * 24"
          r="6"
          fill="currentColor"
        />
        <circle
          v-for="(port, i) of v.right"
          :key="'r' + port"
          :cx="NODE_WIDTH"
          :cy="64 + i * 24"
          r="6"
          fill="currentColor"
        />
      </g>
    </svg>
    <small v-else>空白画布</small>
  </div>
</template>
<style scoped>
.thumbnail {
  display: grid;
  place-items: center;
  padding: 8px;
  width: 100%;
  height: 150px;
  background: #f5f9fb radial-gradient(#d4e0e8 0.9px, transparent 1px) 0 0/15px 15px;
}
.thumbnail svg {
  width: 100%;
  height: 134px;
}
</style>
