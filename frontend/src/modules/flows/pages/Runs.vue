<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ListChecks, RefreshCw, XCircle, ArrowUpRight } from 'lucide-vue-next'
import { request } from '../../../shared/api/api'
import { dateTime } from '../../../shared/format'
import { key, modes, queryId, runStates, useCommand, useEndpoint } from '../requests'
import type { Pipeline, Run, Summary } from '../types'
import ExecutionReport from '../components/ExecutionReport.vue'

interface RunList {
  items: (Summary & { has_unknown_action: boolean })[]
  older: string | null
  newer: string | null
}

const route = useRoute()
const router = useRouter()
const scope = computed(() => ({
  pipeline: queryId(route.query.pipeline) || undefined,
  unknown_only: route.query.unknown_only === '1' ? '1' : undefined,
}))
// 改变筛选或翻页同时清除旧详情，避免在新列表下继续操作上一个运行。
function navigate(change: Record<string, string | undefined> = {}) {
  void router.push({ query: { ...scope.value, ...change } })
}
const filter = computed({
  get: () => scope.value.pipeline || '',
  set: (value: string) => navigate({ pipeline: value || undefined }),
})
const unknownOnly = computed({
  get: () => !!scope.value.unknown_only,
  set: (value: boolean) => navigate({ unknown_only: value ? '1' : undefined }),
})
const paged = computed(() => !!(route.query.before_id || route.query.after_id))
const { data: pipes } = useEndpoint<{ items: Pipeline[] }>('pipelines')
const { data: list, error, reload, loading } = useEndpoint<RunList>(() => {
  const params = new URLSearchParams({ limit: '50' })
  if (filter.value) params.set('pipeline_id', filter.value)
  if (unknownOnly.value) params.set('unknown_only', '1')
  for (const name of ['before_id', 'after_id']) {
    const cursor = queryId(route.query[name])
    if (cursor) params.set(name, cursor)
  }
  return 'runs?' + params
})
const firstId = computed(() => list.value?.items[0]?.id)
const id = computed(() => queryId(route.query.id) || firstId.value)
const atLatest = computed(() => !paged.value && id.value === firstId.value)
// 首条也固定到具体运行。核对回执时，新任务只刷新列表，不替换已展开的详情。
watch(
  [firstId, () => route.query.id],
  ([first, selected]) => {
    if (first && route.name === 'runs' && !queryId(selected))
      void router.replace({ query: { ...route.query, id: first } })
  },
  { flush: 'post' },
)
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
        <h2>运行记录</h2>
        <button aria-label="刷新运行记录" :disabled="loading || fetching" @click="update">
          <RefreshCw />
        </button>
      </div>
      <div class="filters compact">
        <select v-model="filter" aria-label="筛选流程">
          <option value="">全部流程</option>
          <option v-if="filter && !pipes?.items.some((p) => p.id === filter)" :value="filter">
            {{ filter }} · 历史流程
          </option>
          <option v-for="p in pipes?.items" :key="p.id" :value="p.id">{{ p.name }}</option>
        </select>
        <div class="check-row">
          <label class="check"><input type="checkbox" v-model="unknownOnly" />仅结果未知</label>
          <label class="check"><input type="checkbox" v-model="auto" />自动刷新</label>
        </div>
      </div>
      <div class="scroll">
        <button
          v-for="r in list?.items"
          :key="r.id"
          class="flow-choice"
          :class="{ picked: id === r.id }"
          @click="$router.push({ query: { ...route.query, id: r.id } })"
        >
          <div>
            <strong>{{ r.pipeline_name }}</strong
            ><span class="tag" :data-tone="r.status">{{ runStates[r.status] }}</span>
          </div>
          <small>v{{ r.version }} · {{ modes[r.mode] }} · {{ r.row_count }} 行</small>
          <small v-if="r.has_unknown_action" class="uncertain">仿真操作结果未知</small>
          <small>{{ dateTime(r.created_at) }}</small>
        </button>
        <p v-if="error" role="alert">{{ error }}</p>
      </div>
      <div class="flow-page" v-if="!atLatest || list?.older || list?.newer">
        <button
          class="text"
          :disabled="loading || atLatest"
          @click="navigate(paged ? {} : { id: firstId })"
        >
          最新
        </button>
        <button
          class="text"
          :disabled="loading || !list?.newer"
          @click="navigate({ after_id: list?.newer || undefined })"
        >
          上一页
        </button>
        <button
          class="text"
          :disabled="loading || !list?.older"
          @click="navigate({ before_id: list?.older || undefined })"
        >
          下一页
        </button>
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
      <p v-if="list && !list.items.some((r) => r.id === id)" class="flow-info">
        当前查看的运行不在本页，详情仍保留。点击「最新」返回当前筛选的首条记录。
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
      <p v-else-if="paged">当前页没有记录，请返回最新记录。</p>
      <p v-else-if="unknownOnly">当前范围内没有结果未知的仿真操作。</p>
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
.check-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
}
.filters .check {
  font-size: 13px;
}
.flow-choice .uncertain {
  color: var(--amber);
}
</style>
