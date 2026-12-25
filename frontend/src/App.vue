<script setup lang="ts">
import PlatformHealth from './shared/components/PlatformHealth.vue'
import { useAlarms } from './shared/stores/useAlarms'
import { Bell, Box, RefreshCw, MonitorDot, Workflow } from 'lucide-vue-next'
import { computed } from 'vue'
import { useRoute } from 'vue-router'
const route = useRoute()
const alarmPage = computed(() => route.name === 'alerts' || route.name === 'rules')
const alarms = useAlarms()
const monitoring = computed(() => route.name === 'live' || route.name === 'history')
import { storeToRefs } from 'pinia'
import { useTwin } from './shared/stores/useTwin'
const twin = useTwin()
const { data, index, connected, error, notice } = storeToRefs(twin)
const { refresh, start } = twin
start()
</script>
<template>
  <header>
    <div class="brand">
      <svg viewBox="0 0 36 36" fill="none" stroke-width="4" aria-hidden="true">
        <path d="M17 3 3 17l14 14 6-6-8-8 7-7" stroke="#008278" />
        <path d="M19 33 33 19 19 5l-6 6 8 8-7 7" stroke="#16526b" /></svg
      >TwinCore
    </div>
    <span class="model-name">{{ data?.template.name }}</span>
    <button
      class="section-link"
      :class="{ active: !monitoring && !alarmPage && !route.meta.flows }"
      @click="$router.push({ name: 'instances', query: { id: twin.selected || undefined } })"
    >
      <Box />模型
    </button>
    <button
      class="section-link"
      :class="{ active: route.meta.flows }"
      @click="$router.push('/pipelines')"
    >
      <Workflow />流程
    </button>
    <button class="section-link" :class="{ active: monitoring }" @click="$router.push('/live')">
      <MonitorDot />监控
    </button>
    <button class="section-link" :class="{ active: alarmPage }" @click="$router.push('/alerts')">
      <Bell />告警
      <span class="alarm-count" v-if="alarms.active.length || alarms.alarmError">{{
        alarms.alarmError ? '?' : alarms.active.length
      }}</span>
    </button>
    <div class="spacer" />
    <span class="status" :class="{ offline: !connected || error }">{{
      error ? '读取失败' : connected ? '实时同步' : '正在重连'
    }}</span>
    <PlatformHealth :key="data?.model_id" :online="connected && !error && !!data" />
    <button class="refresh" aria-label="刷新模型" title="刷新模型" @click="refresh">
      <RefreshCw />
    </button>
  </header>
  <div id="health-messages" />
  <div v-if="error" class="error" role="alert">
    {{ error }} <button @click="refresh">重试</button>
  </div>

  <RouterView v-if="data && index" :key="data.model_id" />
  <section v-else-if="!error" class="welcome">正在读取模型…</section>
  <div v-if="notice" class="toast" role="status">{{ notice }}</div>
  <footer class="bottom">
    <span>TwinCore　/　模型工作台</span
    ><span
      >关系 {{ index?.edges.length ?? 0 }}　 ·　 结构版本
      {{ data?.structure_revision ?? '—' }}</span
    >
  </footer>
</template>
