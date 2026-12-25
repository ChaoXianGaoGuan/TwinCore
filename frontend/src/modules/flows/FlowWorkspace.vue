<script setup lang="ts">
import { Workflow, Microscope, Cpu, Database, Activity } from 'lucide-vue-next'
import { provide, shallowRef } from 'vue'
import { draftKey } from './derivation'
import type { Derivation } from './types'
import './flows.css'
provide(draftKey, shallowRef<Derivation>())
const tabs = [
  ['pipelines', '流程编排', Workflow],
  ['experiments', '实验归档', Microscope],
  ['algorithms', '算法管理', Cpu],
  ['datasets', '数据集', Database],
  ['runs', '运行记录', Activity],
] as const
</script>
<template>
  <main class="flow-workspace">
    <div class="workspace">
      <div class="tabs">
        <button
          v-for="[id, label, icon] in tabs"
          :key="id"
          :class="{ active: $route.name === id }"
          :aria-current="$route.name === id ? 'page' : undefined"
          @click="$router.push({ name: id })"
        >
          <component :is="icon" />{{ label }}
        </button>
      </div>
      <RouterView />
    </div>
  </main>
</template>
