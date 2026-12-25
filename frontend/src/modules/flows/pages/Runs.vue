<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ListChecks, RefreshCw, XCircle, ArrowUpRight } from 'lucide-vue-next'
import { request } from '../../../shared/api/api'
import { dateTime } from '../../../shared/format'
import { key, modes, queryId, runStates, useCommand, useEndpoint } from '../requests'
import type { Pipeline, Run, Summary } from '../types'
import ExecutionReport from '../components/ExecutionReport.vue'

const route = useRoute()
const filter = ref(queryId(route.query.pipeline))
watch(
  () => route.query.pipeline,
  (v) => {
    filter.value = queryId(v)
  },
)
const { data: pipes } = useEndpoint<{ items: Pipeline[] }>('pipelines')
const {
  data: list,
  error,
  reload,
  loading,
} = useEndpoint<{ items: Summary[] }>(
  () => 'runs?limit=50' + (filter.value ? '&pipeline_id=' + key(filter.value) : ''),
)
const id = computed(() => queryId(route.query.id) || list.value?.items[0]?.id)
const {
  data: run,
  error: issue,
  reload: refresh,
  loading: fetching,
} = useEndpoint<Run>(() => (id.value ? 'runs/' + key(id.value) : ''))
const busy = computed(() => run.value?.status === 'queued' || run.value?.status === 'running')
const { pending, failure, submit } = useCommand()
function update() {
  void reload()
  void refresh()
}
const auto = ref(true)
const triggers: Record<string, string> = {
  manual: '手动运行',
  interval: '定时触发',
  capture: '批次触发',
}
const timer = window.setInterval(() => {
  if (!auto.value || document.hidden || loading.value || fetching.value) return
  void reload()
  if (
    busy.value ||
    run.value?.actions?.some((a) => a.status === 'executing' || a.status === 'pending')
  )
    void refresh()
}, 2500)
onUnmounted(() => clearInterval(timer))
function cancel() {
  const target = id.value
  if (!busy.value || !target) return
  submit(async () => {
    await request('runs/' + key(target) + '/cancel', 'POST', {})
    update()
  })
}
</script>
<template>
  <div class="body flow-split">
    <aside class="flow-list">
      <div class="bar">
        <h2>最近 50 次运行</h2>
        <button aria-label="刷新运行记录" :disabled="loading || fetching" @click="update">
          <RefreshCw />
        </button>
      </div>
      <div class="filters compact">
        <select
          v-model="filter"
          aria-label="筛选流程"
          @change="$router.push({ query: { pipeline: filter || undefined } })"
        >
          <option value="">全部流程</option>
          <option v-for="p in pipes?.items" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
        <label class="check"><input type="checkbox" v-model="auto" />自动刷新</label>
      </div>
      <div class="scroll">
        <button
          v-for="r in list?.items"
          :key="r.id"
          class="flow-choice"
          :class="{ picked: id === r.id }"
          @click="$router.push({ query: { id: r.id, pipeline: filter || undefined } })"
        >
          <div>
            <strong>{{ r.pipeline_name }}</strong
            ><span class="tag" :data-tone="r.status">{{ runStates[r.status] }}</span>
          </div>
          <small>v{{ r.version }} · {{ modes[r.mode] }} · {{ r.row_count }} 行</small>
          <small>{{ dateTime(r.created_at) }}</small>
        </button>
        <p v-if="error" role="alert">{{ error }}</p>
      </div>
    </aside>
    <div class="pad" v-if="run">
      <div class="flow-title">
        <div>
          <h1>
            {{ run.pipeline_name }}
            <span class="tag" :data-tone="run.status">{{ runStates[run.status] }}</span>
          </h1>
          <details>
            <summary>运行 ID</summary>
            <code>{{ run.id }}</code>
          </details>
        </div>
        <div class="flow-line">
          <button class="btn remove" v-if="busy" :disabled="pending" @click="cancel">
            <XCircle />取消运行
          </button>
          <RouterLink
            class="btn"
            :to="{ name: 'pipelines', query: { id: run.pipeline_id, version: run.version } }"
            >查看流程版本 <ArrowUpRight
          /></RouterLink>
        </div>
      </div>
      <p v-if="issue || failure" class="flow-info flow-error" role="alert">
        {{ issue || failure }}
      </p>
      <div class="card section-pad flow-meta">
        <span
          ><small>流程版本</small><b>v{{ run.version }}</b></span
        >
        <span
          ><small>模式</small><b>{{ modes[run.mode] }}</b></span
        >
        <span
          ><small>触发</small><b>{{ triggers[run.trigger] || run.trigger }}</b></span
        >
        <span
          ><small>开始时间</small><b>{{ run.started_at ? dateTime(run.started_at) : '—' }}</b></span
        >
        <span
          ><small>结束时间</small
          ><b>{{ run.finished_at ? dateTime(run.finished_at) : '—' }}</b></span
        >
        <span
          ><small>结果行数</small><b>{{ run.row_count }}</b></span
        >
      </div>
      <ExecutionReport :run="run" :key="run.id" @refresh="update" />
    </div>
    <div v-else class="flow-empty">
      <ListChecks />
      <p v-if="issue || error" role="alert">{{ issue || error }}</p>
      <p v-else-if="loading || fetching">正在读取运行记录…</p>
      <template v-else>
        <h2>暂无运行记录</h2>
        <p>发布流程后手动运行，或启用定时和采集触发。试运行不会保留记录。</p>
        <RouterLink class="btn" :to="{ name: 'pipelines' }">查看流程</RouterLink>
      </template>
    </div>
  </div>
</template>
<style scoped>
.filters {
  padding: 12px 15px 6px;
}
.filters .check {
  font-size: 13px;
}
</style>
