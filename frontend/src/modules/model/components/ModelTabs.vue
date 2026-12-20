<script setup lang="ts">
import { Boxes, Layers, Network, PanelLeft, ListTree } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
const twin = useTwin()
defineEmits<{ sidebar: [] }>()
const tabs = [
  ['instances', '实例管理', Boxes],
  ['types', '实体类型', Layers],
  ['relations', '关系类型', ListTree],
  ['graph', '关系建模', Network],
] as const
</script>
<template>
  <div class="tabs">
    <button class="toggle" aria-label="打开侧栏" @click="$emit('sidebar')"><PanelLeft /></button>
    <button
      v-for="[name, label, icon] in tabs"
      :key="name"
      :class="{ active: $route.name === name }"
      @click="
        $router.push({
          name,
          query: name === 'instances' || name === 'graph' ? { id: twin.selected || undefined } : {},
        })
      "
    >
      <component :is="icon" />{{ label }}
    </button>
  </div>
</template>
