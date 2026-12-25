<script setup lang="ts">
import { ref } from 'vue'
import { request } from '../api/api'
import { dateTime } from '../format'
import { bytesLabel } from '../dataSpec'

interface Workload {
  queue: {
    live: number
    history: number
    limit: number
    reserved_live: number
    queued: number
    oldest_s: number | null
    captures: {
      pipeline_id: string
      name: string
      version: number
      pending: number
      more: boolean
      oldest_s: number | null
    }[]
  }
  files: {
    objects_bytes: number
    datasets_bytes: number
    staging_bytes: number
    partial: boolean
  } | null
}

const data = ref<Workload>()
const checked = ref(0)
const loading = ref(false)
const error = ref('')

async function refresh() {
  loading.value = true
  error.value = ''
  try {
    data.value = await request<Workload>('status/workload')
    checked.value = Date.now() / 1000
  } catch (e) {
    error.value = e instanceof Error ? e.message : '暂时无法读取负载'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="workload">
    <button :disabled="loading" @click="refresh">
      {{ loading ? '正在统计…' : data ? '刷新队列与文件用量' : '查看队列与文件用量' }}
    </button>
    <p v-if="error" role="alert">{{ error }}</p>
    <template v-if="data">
      <small>上次查询 {{ dateTime(checked) }}</small>
      <p>
        实时 {{ data.queue.live }}　历史与回放 {{ data.queue.history }}，
        共用 {{ data.queue.limit }} 个名额，实时预留 {{ data.queue.reserved_live }} 个
      </p>
      <p>
        已排队 {{ data.queue.queued }}
        <span v-if="data.queue.oldest_s !== null">，最长等待 {{ data.queue.oldest_s.toFixed(1) }} 秒</span>
      </p>
      <p v-for="flow in data.queue.captures" :key="flow.pipeline_id">
        {{ flow.name }} v{{ flow.version }}　待入队 {{ flow.pending }}{{ flow.more ? '+' : '' }} 批
        <span v-if="flow.oldest_s !== null">，最早一批已等待 {{ flow.oldest_s.toFixed(1) }} 秒</span>
      </p>
      <p v-if="data.files">
        观测资源 {{ bytesLabel(data.files.objects_bytes) }}，
        训练包与 CSV {{ bytesLabel(data.files.datasets_bytes) }}，
        暂存 {{ bytesLabel(data.files.staging_bytes) }}
        <strong v-if="data.files.partial">仅统计了部分文件，请稍后复查</strong>
      </p>
    </template>
  </section>
</template>

<style scoped>
.workload { padding: 10px 0; overflow-wrap: anywhere }
.workload small { display: block; margin: 8px 0 }
.workload p { margin: 4px 0 }
.workload strong, [role='alert'] { color: #983b15 }
</style>
