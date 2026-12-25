<script setup lang="ts">
import { computed, reactive, watch } from 'vue'
import { dateTime, local } from '../../../shared/format'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import Panel from '../../../shared/components/Panel.vue'
import { key, modes, useCommand, useEndpoint } from '../requests'
import { historyOnly, runOptions, type RunForm } from '../options'
import { labelOf } from '../graph'
import type { Batch, Demo, Options, Page, Pipeline, Run, Session } from '../types'

const props = defineProps<{
  pipe: Pipeline
  preview: boolean
  previous?: Options
  session?: string
  capture?: string
  simulation?: boolean
  opticalDemo?: boolean
}>()
const emit = defineEmits<{ close: []; done: [run: Run, opts: Options] }>()
const { pending, failure, submit } = useCommand()
const twin = useTwin()
const onlyHistory = historyOnly(props.pipe.nodes)
const initial = props.previous,
  now = Math.ceil(Date.now() / 1000)
const hasSet = props.pipe.nodes.some((n) => n.op === 'dataset')
const hasWrite = props.pipe.nodes.some((n) => n.op === 'write')
const hasAction = props.pipe.nodes.some((n) => n.op === 'action')
const hasModel = props.pipe.nodes.some((n) => n.op === 'model')
const sameCapture = props.pipe.nodes.some((n) => n.op === 'signal' && n.params.same_capture)
const form = reactive<RunForm>({
  mode: onlyHistory && initial?.mode !== 'replay' ? 'history' : initial?.mode || 'live',
  session: initial ? initial.session_id || '' : props.session || '',
  capture: initial ? initial.capture_id || '' : props.capture || '',
  range: initial?.start != null,
  start: local(initial?.start ?? now - 3600),
  end: local(initial?.end ?? now),
  align: initial?.anchor ? 'anchor' : initial?.step_s ? 'step' : 'union',
  step: initial?.step_s ?? 1,
  anchor: initial?.anchor || '',
  fill: initial?.fill || 'none',
  maxAge: initial?.max_age_s ?? 5,
  missing: initial?.missing || 'keep',
})
const live = computed(() => form.mode === 'live')
const anchors = props.pipe.nodes.filter((n) => n.op === 'signal' && n.params.role !== 'label')
const { data: sessions, error, loading } = useEndpoint<Page<Session>>('sessions?limit=200')
const {
  data: demo,
  loading: checking,
  error: demoError,
} = useEndpoint<Demo>(props.opticalDemo && hasAction ? 'optical-demo/status' : '')
const unavailable = computed(() => live.value && !props.preview && !!demoError.value)
const needsBatch = computed(
  () =>
    !!demo.value &&
    live.value &&
    !props.preview &&
    (!demo.value.active || !form.capture || demo.value.latest_fast_id !== form.capture),
)
const selected = computed(() => sessions.value?.items.find((s) => s.session_id === form.session))
const { data: batches, error: captureError } = useEndpoint<Page<Batch>>(() =>
  live.value ? 'captures?limit=100' + (form.session ? '&session_id=' + key(form.session) : '') : '',
)
const { data: extraSession } = useEndpoint<Session>(() =>
  form.session && sessions.value && !selected.value ? 'sessions/' + key(form.session) : '',
)
watch(demo, (d) => {
  if (!d?.active || !live.value || form.capture || (form.session && form.session !== d.session_id))
    return
  form.session = d.session_id
  form.capture = d.latest_fast_id || ''
})
const suggest = props.opticalDemo && !initial && !form.session && !form.capture && !live.value
watch(sessions, (list) => {
  // 隔离演示中优先展示与输入匹配的活动会话，由用户在运行前核对。
  if (!suggest || !list || form.session || form.range) return
  const ids = new Set(
    anchors
      .filter((n) => !n.params.independent && typeof n.params.node_id === 'string')
      .map((n) => twin.data!.signals[n.params.node_id || '']?.source_id),
  )
  const session = list.items.find(
    (s) => ids.size === 1 && ids.has(s.source_id) && s.status === 'active',
  )
  if (session) form.session = session.session_id
})
function setSession() {
  form.capture = ''
  form.range = false
}
function execute() {
  submit(async () => {
    const opts = runOptions(
      form,
      props.pipe.nodes,
      props.preview ? undefined : props.pipe.version,
      initial,
    )
    const result = props.preview
      ? await request<Run>(
          'pipelines/preview',
          'POST',
          { pipeline: props.pipe, options: opts },
          undefined,
          120_000,
        )
      : await request<Run>('pipelines/' + key(props.pipe.id) + '/runs', 'POST', opts)
    emit('done', result, opts)
  })
}
</script>
<template>
  <Panel
    :title="preview ? '试运行' : '运行已发布版本 v' + pipe.version"
    :busy="pending"
    :disabled="loading || checking || needsBatch || unavailable"
    :error="failure || error || captureError || (unavailable ? demoError : '')"
    :action="preview ? '开始试运行' : '确认运行'"
    @close="emit('close')"
    @submit="execute"
  >
    <h2>{{ pipe.name }}</h2>
    <p class="flow-info" v-if="preview">
      使用当前画布，仅读取输入并试算。不会保存运行、数据集或写入测点。{{
        hasModel ? '将调用配置的算法服务。' : ''
      }}
    </p>
    <label
      >计算模式<select v-model="form.mode">
        <option
          v-for="(name, id) of modes"
          :key="id"
          :value="id"
          :disabled="id === 'live' && onlyHistory"
        >
          {{ name }}
        </option>
      </select></label
    >
    <label
      >实验会话<select v-model="form.session" :disabled="loading || checking" @change="setSession">
        <option value="">不限定会话</option>
        <option v-if="form.session && !selected" :value="form.session">
          {{ extraSession?.name || form.session }}
        </option>
        <option v-for="s in sessions?.items" :key="s.session_id" :value="s.session_id">
          {{ s.name }} · {{ s.capture_count }} 批 · {{ dateTime(s.started_at) }}
        </option>
      </select></label
    >
    <small v-if="selected"
      >{{ selected.source_id }} · {{ selected.session_id }} ·
      {{ selected.status === 'active' ? '进行中' : '已结束' }}</small
    >
    <p v-if="live && checking" class="flow-info" role="status">正在核对仿真会话和最新快环批次…</p>
    <label v-else-if="live"
      >输入批次<select v-model="form.capture">
        <option value="">自动获取最新值</option>
        <option
          v-if="form.capture && !batches?.items.some((b) => b.capture_id === form.capture)"
          :value="form.capture"
        >
          {{ form.capture }}
        </option>
        <option v-for="b in batches?.items" :key="b.capture_id" :value="b.capture_id">
          {{ b.kind }} · {{ dateTime(b.ended_at) }} · {{ b.capture_id }}
        </option>
      </select></label
    >
    <p v-if="needsBatch" class="flow-info flow-warn">
      仿真操作需要当前会话的最新快环批次。可在实验归档采集新批次，或选择历史回放进行对照。
    </p>
    <small v-if="live && !preview && simulation && hasAction && !opticalDemo">
      请指定活动会话中的采集批次作为仿真依据，未指定时操作会被拒绝。
    </small>
    <template v-if="!live">
      <label v-if="form.session" class="check"
        ><input type="checkbox" v-model="form.range" />限定会话内的时间段</label
      >
      <template v-if="!form.session || form.range">
        <label
          >开始时间<input v-model="form.start" required type="datetime-local" step="any"
        /></label>
        <label
          >结束时间<input v-model="form.end" required type="datetime-local" step="any"
        /></label>
        <small>按浏览器本地时区，含起点、不含终点。可编辑到毫秒，未修改的时间保留原始精度。</small>
      </template>
      <label
        >时间对齐<select v-model="form.align">
          <option value="union">所有观测的原始时刻</option>
          <option value="step">固定时间间隔</option>
          <option value="anchor" :disabled="!anchors.length">指定测点时刻</option>
        </select></label
      >
      <label v-if="form.align === 'step'"
        >间隔（秒）
        <input
          v-model.number="form.step"
          required
          type="number"
          step="any"
          min="0.000001"
          max="31536000"
        />
      </label>
      <label v-if="form.align === 'anchor'"
        >对齐基准<select v-model="form.anchor" required>
          <option disabled value="">选择一个非标签测点</option>
          <option v-for="n of anchors" :key="n.id" :value="n.id">
            {{ labelOf(n) }} · {{ n.id }}
          </option>
        </select></label
      >
      <label
        >缺失值填充<select v-model="form.fill">
          <option value="none">不填充</option>
          <option value="forward">使用前一有效值</option>
        </select></label
      >
      <label v-if="form.fill === 'forward'"
        >最大填充时长（秒）
        <input
          v-model.number="form.maxAge"
          type="number"
          required
          step="any"
          min="0.000001"
          max="31536000"
        />
      </label>
    </template>
    <small v-if="sameCapture"
      >勾选同批的测点按来源和批次类型核对批次 ID，不能仅凭时间相同合并。</small
    >
    <small v-if="live">实时输入缺失时将终止本次计算。</small>
    <label v-else
      >缺失行处理<select v-model="form.missing">
        <option value="keep">保留缺失</option>
        <option value="drop">删除缺失行</option>
        <option value="fail">遇到缺失即失败</option>
      </select></label
    >
    <p v-if="hasSet && form.mode === 'history'" class="flow-info">
      {{ preview ? '正式运行后可下载 CSV 和数据包。' : '本次运行将保存新的训练数据集。' }}
    </p>
    <p v-else-if="!live" class="flow-info">
      历史计算不写回测点或触发仿真操作。{{ form.mode === 'replay' ? '回放不会生成数据集。' : '' }}
    </p>
    <p v-else-if="!preview && (hasAction || hasWrite)" class="flow-info flow-warn">
      {{ hasWrite ? '本次实时运行将更新计算测点。' : ''
      }}{{
        hasAction
          ? simulation
            ? '仿真操作按节点设置请求确认或自动执行，仅限隔离仿真机。'
            : '仅记录仿真建议。'
          : ''
      }}
    </p>
  </Panel>
</template>
