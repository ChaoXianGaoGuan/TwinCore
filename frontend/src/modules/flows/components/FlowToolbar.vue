<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  Activity,
  Archive,
  ArrowLeft,
  CheckCheck,
  ChevronDown,
  Copy,
  Eye,
  PanelLeft,
  Pause,
  Play,
  Redo2,
  RefreshCw,
  Rocket,
  Save,
  Settings2,
  Timer,
  Undo2,
} from 'lucide-vue-next'
import FlowRelease from './FlowRelease.vue'
import { triggerLabel } from '../graph'
import type { Pipeline } from '../types'

const props = defineProps<{
  pipe: Pipeline
  latest?: Pipeline
  versions: Pipeline[]
  readonly?: boolean
  dirty: boolean
  busy: boolean
  palette: boolean
  canUndo: boolean
  canRedo: boolean
  validated?: number
  hasResult: boolean
}>()
const emit = defineEmits<{
  open: [panel: 'settings' | 'preview' | 'live' | 'report']
  undo: [redo: boolean]
  togglePalette: []
  validate: []
  save: [asCopy: boolean]
  reload: []
  updated: [updated: Pipeline, published: boolean]
  archived: []
}>()
const router = useRouter()
const panel = ref<'publish' | 'schedule' | 'archive'>()
const pending = computed(() => props.busy || !!panel.value)
const archived = computed(() => !!props.pipe.archived)
const current = computed(() => (props.readonly ? props.latest : props.pipe))
const published = computed(() => current.value?.published_version)
const releaseInfo = computed(() => props.versions.find((v) => v.version === published.value))
const releasedTrigger = computed(
  () => current.value?.published_trigger ?? releaseInfo.value?.trigger,
)
const enabled = computed(() => current.value?.enabled)
const publishedHere = computed(
  () => !archived.value && published.value === props.pipe.version && !props.dirty,
)
const canEnable = computed(
  () => published.value && releasedTrigger.value && releasedTrigger.value.kind !== 'manual',
)
function version(v: string) {
  router.push({ name: 'pipelines', query: { id: props.pipe.id, version: v || undefined } })
}
function changeVersion(event: Event) {
  const select = event.target as HTMLSelectElement
  const next = select.value
  // 未保存提示被取消时路由不变，选择器也应继续指向当前版本。
  select.value = props.readonly ? String(props.pipe.version) : ''
  version(next)
}
function fork() {
  router.push({
    name: 'pipelines',
    query: { new: 'clone', from: props.pipe.id, version: props.pipe.version },
  })
}
</script>
<template>
  <div class="editor-top">
    <button
      class="icon-btn"
      title="返回流程列表"
      aria-label="返回流程列表"
      @click="router.push({ name: 'pipelines' })"
    >
      <ArrowLeft />
    </button>
    <button
      class="pipe-name"
      :disabled="readonly || pending"
      @click="emit('open', 'settings')"
      title="流程设置"
    >
      <strong>{{ pipe.name }}</strong
      ><Settings2 v-if="!readonly" />
    </button>
    <span v-if="archived" class="tag">已归档 · 只读</span>
    <span v-else-if="readonly" class="tag">版本快照</span>
    <span
      v-else
      class="tag"
      :data-tone="dirty || !pipe.version ? 'warn' : publishedHere ? 'ok' : ''"
    >
      {{ dirty || !pipe.version ? '未保存' : publishedHere ? '已发布' : '草稿' }}
    </span>
    <label v-if="pipe.version" class="choose-version">
      <span>v{{ pipe.version }}</span
      ><ChevronDown :size="13" />
      <select
        :value="readonly ? String(pipe.version) : ''"
        aria-label="切换流程版本"
        :disabled="pending"
        @change="changeVersion"
      >
        <option v-if="!archived" value="">返回编辑 · 最新版本</option>
        <option v-for="v in versions" :key="v.version" :value="String(v.version)">
          v{{ v.version }} {{ v.version === published ? '· 当前发布' : '' }}
        </option>
      </select>
    </label>
    <span class="spacer" />
    <div v-if="!archived" class="editor-actions">
      <button class="btn" :disabled="pending" @click="emit('validate')"><CheckCheck />校验</button>
      <button class="btn" :disabled="pending" @click="emit('open', 'preview')">
        <Eye />试运行
      </button>
      <template v-if="!readonly">
        <button
          class="btn"
          :class="{ primary: dirty || !pipe.version }"
          title="Ctrl + S"
          :disabled="pending || (!!pipe.version && !dirty)"
          @click="emit('save', false)"
        >
          <Save />保存草稿
        </button>
        <button
          class="btn"
          :class="{ primary: !dirty && !!pipe.version && !publishedHere }"
          :disabled="pending || dirty || !pipe.version || publishedHere"
          @click="panel = 'publish'"
        >
          <Rocket />发布
        </button>
      </template>
      <button v-else class="btn" @click="version('')">编辑最新版</button>
      <button
        class="btn primary"
        :disabled="pending || !publishedHere"
        @click="emit('open', 'live')"
      >
        <Play />运行
      </button>
    </div>
  </div>
  <div class="editor-sub">
    <template v-if="!readonly">
      <button
        class="icon-btn"
        :aria-pressed="palette"
        title="节点库"
        aria-label="节点库"
        @click="emit('togglePalette')"
      >
        <PanelLeft />
      </button>
      <button
        class="icon-btn"
        :disabled="pending || !canUndo"
        @click="emit('undo', false)"
        title="撤销"
        aria-label="撤销"
      >
        <Undo2 />
      </button>
      <button
        class="icon-btn"
        :disabled="pending || !canRedo"
        @click="emit('undo', true)"
        title="重做"
        aria-label="重做"
      >
        <Redo2 />
      </button>
      <button
        class="icon-btn"
        aria-label="流程设置"
        title="流程设置"
        :disabled="pending"
        @click="emit('open', 'settings')"
      >
        <Settings2 />
      </button>
    </template>
    <span class="trigger">
      <Timer :size="14" />{{ published && !publishedHere ? '画布 · ' : ''
      }}{{ triggerLabel(pipe.trigger) }}
    </span>
    <span v-if="published && !publishedHere" class="tag">
      已发布 v{{ published }}{{ releasedTrigger ? ' · ' + triggerLabel(releasedTrigger) : '' }}
    </span>
    <button
      v-if="(canEnable || enabled) && !readonly"
      class="schedule"
      :disabled="pending"
      @click="panel = 'schedule'"
    >
      <Pause v-if="enabled" /><Play v-else />{{ enabled ? '暂停调度' : '启用调度' }}
    </button>
    <span class="tag" v-if="enabled" data-tone="ok">调度中</span>
    <span class="spacer" />
    <span v-if="validated" class="tag" data-tone="ok">{{ validated }} 个节点校验通过</span>
    <button v-if="hasResult" class="text" @click="emit('open', 'report')">试运行结果</button>
    <button
      v-if="!readonly && pipe.version"
      title="重载服务器版本"
      aria-label="重载服务器版本"
      class="icon-btn"
      :disabled="pending"
      @click="emit('reload')"
    >
      <RefreshCw />
    </button>
    <button
      v-if="!readonly && (dirty || !pipe.version)"
      class="text"
      :disabled="pending"
      @click="emit('save', true)"
    >
      <Copy />另存为新流程
    </button>
    <button
      v-else-if="pipe.version"
      title="复制已保存版本"
      aria-label="复制已保存版本"
      class="icon-btn"
      :disabled="pending"
      @click="fork"
    >
      <Copy />
    </button>
    <RouterLink v-if="pipe.version" :to="{ name: 'runs', query: { pipeline: pipe.id } }"
      ><Activity />运行记录</RouterLink
    >
    <button
      v-if="!readonly && pipe.version"
      class="icon-btn"
      title="归档流程"
      aria-label="归档流程"
      :disabled="enabled || dirty || pending"
      @click="panel = 'archive'"
    >
      <Archive />
    </button>
  </div>

  <FlowRelease
    v-if="panel"
    :command="panel"
    :pipe="pipe"
    :published-name="releaseInfo?.name"
    :published-here="publishedHere"
    @close="panel = undefined"
    @updated="emit('updated', $event, panel === 'publish')"
    @archived="emit('archived')"
  />
</template>
<style scoped>
.editor-top,
.editor-actions,
.editor-sub {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.editor-top,
.editor-sub {
  background: white;
  border-bottom: 1px solid var(--line);
  padding: 10px 16px;
}
.editor-sub {
  padding: 4px 16px;
  gap: 6px;
  font-size: 13px;
  min-height: 39px;
}
.editor-sub .icon-btn[aria-pressed='true'] {
  color: var(--teal);
  background: var(--soft);
}
.editor-sub .schedule {
  color: var(--teal);
  margin-left: 5px;
}
.editor-sub .trigger {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--muted);
  max-width: 220px;
  overflow-wrap: anywhere;
}
.pipe-name {
  min-width: 0;
  max-width: min(30vw, 350px);
  justify-content: start;
  font-size: 16px;
}
.pipe-name:disabled {
  opacity: 1;
}
.pipe-name strong {
  white-space: nowrap;
  max-width: 100%;
  text-overflow: ellipsis;
  overflow: hidden;
}
.pipe-name svg {
  color: var(--muted);
}
.choose-version {
  display: flex;
  position: relative;
  align-items: center;
  gap: 3px;
  font-size: 13px;
  color: var(--muted);
}
.choose-version select {
  position: absolute;
  inset: 0;
  width: 100%;
  opacity: 0;
  cursor: pointer;
}
.choose-version:focus-within {
  outline: 2px solid var(--teal);
}
@media (max-width: 1100px) {
  .editor-top {
    padding: 7px 10px;
    gap: 5px;
  }
  .editor-sub {
    padding: 4px 10px;
  }
  .editor-actions {
    gap: 4px;
  }
  .editor-actions .btn {
    padding: 6px 9px;
  }
}
@media (max-width: 760px) {
  .pipe-name {
    max-width: 50vw;
  }
  .editor-top {
    gap: 5px;
    padding: 4px 6px 7px;
  }
  .editor-sub {
    gap: 4px;
    padding: 2px 6px;
    min-height: 35px;
    flex-wrap: nowrap;
    overflow: auto;
    flex: none;
  }
  .editor-sub > * {
    flex: none;
    white-space: nowrap;
  }
  .editor-actions {
    width: 100%;
    flex-wrap: nowrap;
    overflow: auto;
  }
  .editor-actions .btn {
    flex: 1;
  }
  .editor-actions .btn svg {
    display: none;
  }
}
</style>
