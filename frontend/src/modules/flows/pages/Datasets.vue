<script setup lang="ts">
import { computed, inject, ref, watch } from 'vue'
import {
  Database,
  Download,
  FileArchive,
  RefreshCw,
  Search,
  ArrowUpRight,
  Workflow,
} from 'lucide-vue-next'
import { useRoute, useRouter } from 'vue-router'
import { bytesLabel } from '../../../shared/dataSpec'
import { dateTime } from '../../../shared/format'
import { key, queryId, useEndpoint } from '../requests'
import type { Dataset, DatasetDetail, Derivation, Page } from '../types'
import { draftKey } from '../derivation'
import DeriveForm from '../components/DeriveForm.vue'
import PreviewTable from '../components/PreviewTable.vue'
const route = useRoute()
const deriving = ref(false),
  draft = inject(draftKey)!,
  router = useRouter()
function openDraft(result: Derivation) {
  deriving.value = false
  draft.value = result
  router.push({ name: 'pipelines', query: { new: 'derived', draft: result.pipeline.id } })
}
const limit = 50
const term = computed(() => queryId(route.query.q))
const search = ref(term.value)
const page = computed(() => {
  const n = Number(route.query.page)
  return Number.isSafeInteger(n) && n > 0 && n <= Number.MAX_SAFE_INTEGER / limit ? n : 1
})
const offset = computed(() => (page.value - 1) * limit)
watch(term, (q) => (search.value = q))
watch(search, (q, _, cleanup) => {
  if (q.trim() === term.value) return
  const timer = window.setTimeout(
    () => router.replace({ query: { q: q.trim() || undefined } }),
    200,
  )
  cleanup(() => window.clearTimeout(timer))
})
function turn(delta: number) {
  router.push({ query: { q: term.value || undefined, page: page.value + delta } })
}
const {
  data: list,
  error,
  loading,
  reload,
} = useEndpoint<Page<Dataset>>(
  () => 'datasets?limit=' + limit + '&offset=' + offset.value + '&q=' + key(term.value),
)
const selected = computed(() => queryId(route.query.id) || list.value?.items[0]?.id)
const {
  data: item,
  error: issue,
  loading: fetching,
  reload: refresh,
} = useEndpoint<DatasetDetail>(() => (selected.value ? 'datasets/' + key(selected.value) : ''))
function refreshAll() {
  void reload()
  void refresh()
}
</script>
<template>
  <div class="body flow-split">
    <aside class="flow-list">
      <div class="bar">
        <h2>
          数据集 <b>{{ list?.total ?? '—' }}</b>
        </h2>
        <button aria-label="刷新数据集" @click="refreshAll" :disabled="loading || fetching">
          <RefreshCw />
        </button>
      </div>
      <label class="search"
        ><Search /><input
          v-model="search"
          maxlength="256"
          placeholder="搜索全部名称、ID 或流程 ID"
          aria-label="搜索数据集"
      /></label>
      <div class="scroll">
        <button
          v-for="d in list?.items"
          :key="d.id"
          class="flow-choice"
          :class="{ picked: selected === d.id }"
          @click="router.push({ query: { ...route.query, id: d.id } })"
        >
          <div>
            <strong>{{ d.name }}</strong
            ><span class="tag">{{ d.row_count }} 行</span>
          </div>
          <small>{{ dateTime(d.created_at) }} · v{{ d.version }}</small>
        </button>
        <small v-if="list && !list.items.length && term">未找到匹配的数据集</small>
        <p v-if="error" role="alert">{{ error }}</p>
      </div>
      <div class="flow-page" v-if="list && (list.total || page > 1)">
        <button class="text" :disabled="page <= 1 || loading" @click="turn(-1)">上一页</button>
        <span role="status"
          >{{ list.items.length ? offset + 1 + '–' + (offset + list.items.length) : 0 }} /
          {{ list.total }}</span
        >
        <button class="text" :disabled="offset + limit >= list.total || loading" @click="turn(1)">
          下一页
        </button>
      </div>
    </aside>
    <div v-if="item" class="pad">
      <div class="flow-title">
        <div>
          <h1>{{ item.name }}</h1>
          <small>{{ dateTime(item.created_at) }} 生成 · {{ bytesLabel(item.size_bytes) }}</small>
        </div>
        <div class="flow-line">
          <button v-if="item.manifest?.features?.length" class="btn" @click="deriving = true">
            <Workflow />复用特征接入算法
          </button>
          <a class="btn" :href="'/api/datasets/' + key(item.id) + '/download?format=csv'" download
            ><Download />下载 CSV</a
          >
          <a
            class="btn primary"
            :href="'/api/datasets/' + key(item.id) + '/download?format=zip'"
            download
            ><FileArchive />完整数据包</a
          >
        </div>
      </div>
      <div v-if="issue" class="flow-info flow-error" role="alert">{{ issue }}</div>
      <div class="flow-line">
        <RouterLink
          :to="{ name: 'pipelines', query: { id: item.pipeline_id, version: item.version } }"
          >来源流程 v{{ item.version }} <ArrowUpRight
        /></RouterLink>
        <RouterLink :to="{ name: 'runs', query: { id: item.run_id } }"
          >生成记录 <ArrowUpRight
        /></RouterLink>
      </div>
      <p v-for="warning in item.manifest.warnings" :key="warning" class="flow-info" role="alert">
        {{ warning }}
      </p>
      <p v-if="item.has_arrays" class="flow-info">
        CSV 中的数组列保存文件引用。训练时请下载完整数据包，同时保留 NPY 文件与清单。
      </p>
      <PreviewTable :data="item" :manifest="item.manifest" />
      <DeriveForm v-if="deriving" :item="item" @close="deriving = false" @open="openDraft" />
      <details class="card section-pad" :key="item.id">
        <summary>生成清单与追溯信息</summary>
        <pre>{{ JSON.stringify(item.manifest, null, 2) }}</pre>
      </details>
    </div>
    <div v-else class="flow-empty">
      <Database />
      <p v-if="issue || error" role="alert">{{ issue || error }}</p>
      <p v-else-if="loading || fetching">正在读取数据集…</p>
      <p v-else-if="page > 1 || term">没有匹配的结果，请调整搜索或页码。</p>
      <template v-else>
        <h2>还没有数据集</h2>
        <p>在流程中连接测点到数据集节点，发布后选择历史批处理。试运行仅预览，不会生成文件。</p>
        <RouterLink class="btn primary" :to="{ name: 'pipelines', query: { new: 'dataset' } }"
          >新建训练集流程</RouterLink
        >
      </template>
    </div>
  </div>
</template>
