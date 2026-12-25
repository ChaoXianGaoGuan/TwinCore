<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ClipboardList,
  Filter,
  Microscope,
  Plus,
  RefreshCw,
  Square,
  Workflow,
} from 'lucide-vue-next'
import { dateTime } from '../../../shared/format'
import CaptureDetail from '../components/CaptureDetail.vue'
import DemoConsole from '../components/DemoConsole.vue'
import SessionForm from '../components/SessionForm.vue'
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import { key, queryId, useEndpoint } from '../requests'
import type { Algorithms, Batch, Capture, Demo, Page, Session } from '../types'

const route = useRoute(),
  router = useRouter()
const sessionId = computed(() => queryId(route.query.session))
const kind = ref(''),
  type = computed(() => queryId(route.query.kind))
watch(type, (v) => (kind.value = v), { immediate: true })
const page = computed(() => Math.max(0, Math.trunc(Number(route.query.page) || 0)))
const sessionPage = ref(0),
  editing = ref<'new' | 'close'>()
const state = { active: '进行中', completed: '已结束', interrupted: '已中断' }
const { data: config } = useEndpoint<Algorithms>('algorithms')
const { data: demo, reload: check } = useEndpoint<Demo>(() =>
  config.value?.optical_demo ? 'optical-demo/status' : '',
)
const {
  data: sessions,
  error,
  reload: reloadSessions,
} = useEndpoint<Page<Session>>(() => 'sessions?limit=25&offset=' + sessionPage.value * 25)
const {
  data: session,
  error: sessionError,
  reload: reloadSession,
} = useEndpoint<Session>(() => (sessionId.value ? 'sessions/' + key(sessionId.value) : ''))
const {
  data: batches,
  error: batchError,
  loading,
  reload: reloadList,
} = useEndpoint<Page<Batch>>(
  () =>
    'captures?limit=20&offset=' +
    page.value * 20 +
    (sessionId.value ? '&session_id=' + key(sessionId.value) : '') +
    (type.value ? '&kind=' + key(type.value) : ''),
)
const captureId = computed(
  () => queryId(route.query.capture) || batches.value?.items[0]?.capture_id,
)
const {
  data: capture,
  error: captureError,
  reload: reloadCapture,
} = useEndpoint<Capture>(() => (captureId.value ? 'captures/' + key(captureId.value) : ''))
const mismatch = computed(
  () => sessionId.value && capture.value && capture.value.session_id !== sessionId.value,
)
function refresh() {
  void reloadSessions()
  void reloadSession()
  void reloadList()
  void reloadCapture()
  void check()
}
async function saved(s: Session) {
  editing.value = undefined
  await router.push({ query: { session: s.session_id } })
  sessionPage.value = 0
  refresh()
}
async function recorded(row: Batch) {
  await router.push({ query: { session: row.session_id || undefined, capture: row.capture_id } })
  refresh()
}
function turn(delta: number) {
  router.push({
    query: {
      session: sessionId.value || undefined,
      kind: type.value || undefined,
      page: page.value + delta,
    },
  })
}
</script>
<template>
  <div class="body flow-split">
    <aside class="flow-list">
      <div class="bar">
        <h2>
          实验会话 <b>{{ sessions?.total ?? '—' }}</b>
        </h2>
        <button class="text" @click="editing = 'new'"><Plus />新建会话</button>
      </div>
      <div class="scroll">
        <button
          class="flow-choice"
          :class="{ picked: !sessionId }"
          @click="router.push({ name: 'experiments' })"
        >
          <div><strong>全部采集批次</strong><ClipboardList :size="16" /></div>
          <small>含未关联会话的独立批次</small>
        </button>
        <button
          v-for="s in sessions?.items"
          :key="s.session_id"
          class="flow-choice"
          :class="{ picked: sessionId === s.session_id }"
          @click="router.push({ query: { session: s.session_id } })"
        >
          <div>
            <strong>{{ s.name }}</strong
            ><span class="tag" :data-tone="s.status">{{ state[s.status] }}</span>
          </div>
          <small>{{ s.source_id }} · {{ s.capture_count }} 个批次</small>
          <small>{{ dateTime(s.started_at) }}</small>
        </button>
        <p v-if="error" role="alert">{{ error }}</p>
      </div>
      <div class="flow-page" v-if="sessionPage || (sessions?.total || 0) > 25">
        <button class="text" :disabled="sessionPage === 0" @click="sessionPage--">上一页</button>
        <span>第 {{ sessionPage + 1 }} 页</span>
        <button
          class="text"
          :disabled="(sessionPage + 1) * 25 >= (sessions?.total || 0)"
          @click="sessionPage++"
        >
          下一页
        </button>
      </div>
    </aside>
    <div class="pad">
      <div class="flow-title">
        <div>
          <h1>{{ session?.name || (sessionId ? '实验会话' : '全部采集批次') }}</h1>
          <small v-if="session"
            >{{ session.source_id }} · {{ dateTime(session.started_at) }} 至
            {{ session.ended_at == null ? '现在' : dateTime(session.ended_at) }}</small
          >
          <small v-else>按数据源的原始关联，查阅帧、仪器回读与实验上下文。</small>
        </div>
        <div class="flow-line">
          <button class="btn" @click="refresh" :disabled="loading"><RefreshCw />刷新</button>
          <button
            v-if="session?.status === 'active' && session.session_id !== demo?.session_id"
            class="btn"
            @click="editing = 'close'"
          >
            <Square />结束会话
          </button>
          <RouterLink
            v-if="capture && !mismatch"
            class="btn"
            :to="{
              name: 'pipelines',
              query: { new: 'dataset', session: capture.session_id, capture: capture.capture_id },
            }"
            ><Workflow />构建数据集</RouterLink
          >
        </div>
      </div>
      <DemoConsole :status="demo" v-if="demo?.enabled" @recorded="recorded" />
      <details v-if="session" class="card section-pad" :key="session.session_id">
        <summary>会话配置与标定</summary>
        <p v-if="session.description">{{ session.description }}</p>
        <TechnicalInfo :fields="{ 会话: session.session_id, 实验对象: session.subject_id }" />
        <pre>{{ JSON.stringify(session.context, null, 2) }}</pre>
      </details>
      <div
        v-if="sessionError || batchError || captureError || mismatch"
        class="flow-info flow-error"
        role="alert"
      >
        {{ sessionError || batchError || captureError || '此批次不属于当前会话，请重新选择批次。' }}
      </div>
      <div class="batch-view">
        <section class="card">
          <div class="bar">
            <h2>
              批次 <b>{{ batches?.total ?? '—' }}</b>
            </h2>
          </div>
          <div class="flow-line compact filter">
            <input
              v-model="kind"
              placeholder="类别，如 fast_loop"
              aria-label="采集类别"
              class="flow-field"
              @keydown.enter="
                router.push({
                  query: { session: sessionId || undefined, kind: kind.trim() || undefined },
                })
              "
            />
            <button
              class="icon-btn"
              aria-label="按类别筛选"
              @click="
                router.push({
                  query: { session: sessionId || undefined, kind: kind.trim() || undefined },
                })
              "
            >
              <Filter />
            </button>
          </div>
          <div class="batch-list">
            <button
              v-for="b in batches?.items"
              :key="b.capture_id"
              class="flow-choice"
              :class="{ picked: captureId === b.capture_id }"
              :title="b.capture_id"
              @click="router.push({ query: { ...route.query, capture: b.capture_id } })"
            >
              <div>
                <strong>{{ b.kind }}</strong
                ><small>{{ b.sample_count }} 条</small>
              </div>
              <small>{{ dateTime(b.started_at) }}</small>
              <small v-if="!sessionId">{{ b.source_id }}</small>
            </button>
            <p class="empty" v-if="!batches?.items.length">
              {{ loading ? '加载中…' : '暂无批次' }}
            </p>
          </div>
          <div class="flow-page" v-if="page || (batches?.total || 0) > 20">
            <button class="text" :disabled="page === 0" @click="turn(-1)">上一页</button>
            <span>第 {{ page + 1 }} 页</span>
            <button
              class="text"
              :disabled="(page + 1) * 20 >= (batches?.total || 0)"
              @click="turn(1)"
            >
              下一页
            </button>
          </div>
        </section>
        <CaptureDetail v-if="capture && !mismatch" :capture="capture" />
        <div v-else-if="!loading && !captureId" class="card flow-empty">
          <Microscope />
          <h2>等待采集归档</h2>
          <p>采集程序通过批次接口提交观测。普通测点的独立采样仍在历史分析中查看。</p>
        </div>
      </div>
    </div>
    <SessionForm
      v-if="editing"
      :closing="editing === 'close' ? session : undefined"
      @close="editing = undefined"
      @saved="saved"
    />
  </div>
</template>
<style scoped>
.batch-view {
  display: grid;
  align-items: start;
  grid-template-columns: clamp(210px, 19vw, 262px) minmax(0, 1fr);
  gap: 14px;
}
.batch-list {
  max-height: 640px;
  overflow: auto;
  padding: 6px;
}
.filter {
  padding: 12px 10px 0;
}
@media (max-width: 1024px) {
  .batch-view {
    grid-template-columns: minmax(0, 1fr);
  }
  .batch-list {
    display: flex;
    gap: 4px;
  }
  .batch-list .flow-choice {
    width: 186px;
    flex: none;
  }
}
</style>
