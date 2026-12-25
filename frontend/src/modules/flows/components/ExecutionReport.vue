<script setup lang="ts">
import { AlertCircle, ArrowUpRight, FileCheck2, CircleDot, ClipboardCheck } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { request } from '../../../shared/api/api'
import { dateTime } from '../../../shared/format'
import Panel from '../../../shared/components/Panel.vue'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { actionStates, display, key, useCommand } from '../requests'
import { useActionClock } from '../useActionClock'
import type { Operation, Run } from '../types'
import PreviewTable from './PreviewTable.vue'
import ActionSummary from './ActionSummary.vue'

const props = defineProps<{ run: Run; preview?: boolean; labels?: Record<string, string> }>()
const emit = defineEmits<{ refresh: [] }>()
const twin = useTwin()
const published = computed(() => Object.entries(props.run.trace?.published || {}))
const capture = computed(() => props.run.trace?.capture_id || props.run.options?.capture_id)
const session = computed(() => props.run.trace?.session_id || props.run.options?.session_id)
const confirm = ref<{ op: Operation; apply: boolean }>()
const { pending, failure, submit } = useCommand()
const { expired, sync } = useActionClock(() => props.run)
const blocked = computed(() => {
  const choice = confirm.value
  if (!choice) return ''
  const latest = props.run.actions?.find((action) => action.id === choice.op.id)
  if (latest?.status !== 'pending' || choice.op.run_id !== props.run.id)
    return '建议状态已改变，请关闭面板核对。'
  return choice.apply && expired(latest) ? '建议已过期，请重新采集并运行。' : ''
})
const shown = computed(() =>
  Object.entries(props.run.outputs || {}).flatMap(([id, ports]) =>
    Object.entries(ports || {}).map(([name, value]) => ({ id, name, value })),
  ),
)
async function decide() {
  // 切回后台标签页时计时器可能尚未触发，提交前再核对一次。
  sync()
  const choice = confirm.value
  if (!choice || props.preview || blocked.value) return
  await submit(async () => {
    await request(
      'actions/' + key(choice.op.id) + '/' + (choice.apply ? 'confirm' : 'reject'),
      'POST',
      {},
    )
    confirm.value = undefined
  })
  emit('refresh')
}
function decideOn(op: Operation, apply: boolean) {
  sync()
  if (apply && expired(op)) return
  failure.value = ''
  confirm.value = { op, apply }
}
</script>
<template>
  <div class="stack">
    <div v-if="run.error" class="flow-info flow-error flow-line" role="alert">
      <AlertCircle :size="16" />{{ run.error }}
    </div>
    <div v-if="run.dataset_id && !preview" class="card section-pad flow-line">
      <FileCheck2 :size="20" color="var(--teal)" />已生成数据集
      <RouterLink :to="{ name: 'datasets', query: { id: run.dataset_id } }"
        >查看并下载 <ArrowUpRight
      /></RouterLink>
    </div>
    <section v-if="run.actions?.length" class="card">
      <div class="bar">
        <ClipboardCheck :size="18" />
        <h2>仿真操作</h2>
        <small>仅限本机隔离演示</small>
      </div>
      <div class="section-pad" v-for="op in run.actions" :key="op.id">
        <div class="flow-line">
          <strong>{{ op.operation }}</strong
          ><span
            v-if="op.status === 'applied' && op.result?.verification?.valid === false"
            class="tag"
            data-tone="warn"
            >已执行 · 效果待核对</span
          ><span v-else-if="expired(op)" class="tag" data-tone="warn">已过期</span>
          <span v-else class="tag" :data-tone="op.status">{{ actionStates[op.status] }}</span>
          <small v-if="op.created_at">{{ dateTime(op.created_at) }}</small>
          <template v-if="op.status === 'pending' && !preview">
            <span class="spacer" />
            <button class="btn" @click="decideOn(op, false)">拒绝</button>
            <button class="btn primary" :disabled="expired(op)" @click="decideOn(op, true)">
              核对仿真参数
            </button>
          </template>
        </div>
        <ActionSummary :op="op" />
        <p v-if="expired(op)" class="flow-info flow-warn">如需执行仿真，请重新采集并运行。</p>
        <p v-if="op.error" role="alert">{{ op.error }}</p>
        <div v-if="op.status === 'unknown'" class="flow-info flow-warn">
          请先核对执行回执与最新回读，不要重复提交。
        </div>
      </div>
    </section>
    <section v-if="published.length" class="card">
      <div class="bar">
        <CircleDot :size="17" />
        <h2>已写入计算测点</h2>
        <small>本次提交的观测</small>
      </div>
      <div v-for="[id, reading] of published" :key="id" class="section-pad">
        <div class="flow-line">
          <strong>{{ twin.index!.shortLabel(id) || id }}</strong>
          <small>{{ dateTime(reading.collected_at) }}</small>
          <span class="spacer" />
          <RouterLink v-if="twin.data!.signals[id]" :to="{ name: 'live', query: { id } }"
            >实时监控 <ArrowUpRight
          /></RouterLink>
        </div>
        <MeasurementValue :reading="reading" :signal="twin.data!.signals[id]" expandable />
      </div>
    </section>
    <PreviewTable :data="run" :labels="labels" />
    <details v-if="shown.length" :open="!run.columns?.length" class="card section-pad">
      <summary><CircleDot :size="14" /> 节点输出 · 最后一行</summary>
      <div class="scroll">
        <table class="flow-table">
          <thead>
            <tr>
              <th>节点</th>
              <th>输出端口</th>
              <th>内容</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="out in shown" :key="out.id + '.' + out.name">
              <td>{{ labels?.[out.id] || out.id }}</td>
              <td>{{ out.name }}</td>
              <td>
                <code>{{ display(out.value) }}</code>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </details>
    <details class="card section-pad" v-if="run.logs?.length" :open="!!run.error">
      <summary>运行日志</summary>
      <div v-for="(line, i) in run.logs" :key="i">
        <code>{{ line }}</code>
      </div>
    </details>
    <details class="card section-pad" v-if="run.trace || run.options">
      <summary>输入依据与运行参数</summary>
      <div class="flow-line" v-if="capture || session">
        <RouterLink :to="{ name: 'experiments', query: { capture, session } }"
          >查看实验归档 <ArrowUpRight
        /></RouterLink>
      </div>
      <pre>{{ JSON.stringify({ options: run.options, trace: run.trace }, null, 2) }}</pre>
    </details>
    <Panel
      v-if="confirm"
      :title="confirm.apply ? '确认仿真操作' : '拒绝建议'"
      :action="confirm.apply ? '确认执行仿真' : '确认拒绝'"
      :error="failure || blocked"
      :disabled="!!blocked"
      :busy="pending"
      :danger="confirm.apply"
      @close="confirm = undefined"
      @submit="decide"
    >
      <strong>{{ confirm.op.operation }}</strong>
      <p>本次运行 {{ run.id }} · v{{ run.version }}</p>
      <pre>{{ JSON.stringify(confirm.op.parameters, null, 2) }}</pre>
      <p class="flow-info flow-warn" v-if="confirm.apply">
        本次确认会改变隔离仿真机的状态。执行后请核对回读与复测批次。
      </p>
      <p v-else>拒绝后，这条建议不会提交给仿真机。</p>
    </Panel>
  </div>
</template>
