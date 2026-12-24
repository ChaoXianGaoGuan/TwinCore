<script setup lang="ts">
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAlarms } from '../../../shared/stores/useAlarms'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import { dateTime, qualities } from '../../../shared/format'
import { reasons, status } from '../alerts'
import { condition, type Incident } from '../../../shared/alarms'
const route = useRoute(),
  router = useRouter(),
  twin = useTwin()
const alarms = useAlarms()
function replay() {
  const a = current.value
  if (!a) return
  alarms.replay = a
  alarms.origin = route.fullPath
  alarms.pages = [...cursors.value]
  router.push({ name: 'history', query: { event: a.id, model: twin.data!.model_id } })
}
const items = ref<Incident[]>([]),
  selected = ref(0),
  busy = ref(false),
  loading = ref(false),
  error = ref(''),
  problem = ref('')
const current = computed(() => items.value.find((a) => a.id === selected.value) ?? items.value[0])
const point = computed(() => current.value?.node_id && twin.index!.nodes.get(current.value.node_id))
const canAnalyze = computed(
  () => !!point.value && Object.hasOwn(twin.data!.signals, point.value.node_id),
)
const active = ref(''),
  ack = ref(''),
  node = ref(''),
  rule = ref(''),
  from = ref(''),
  to = ref('')
const name = (a: Incident) =>
  a.node_id ? twin.index!.label(a.node_id) : a.topic === 'system/storage' ? '系统存储' : a.topic
const cursors = ref<string[]>([]),
  next = ref<string | null>(null),
  version = ref(0)
const when = (s: number | null) => (s === null ? '时间未知' : dateTime(s))
function filter() {
  if (from.value && to.value && Date.parse(from.value) >= Date.parse(to.value)) {
    problem.value = '结束时间必须晚于开始时间'
    return
  }
  problem.value = ''
  const query = {
    node: node.value || undefined,
    rule: rule.value || undefined,
    active: active.value || undefined,
    ack: ack.value || undefined,
    from: from.value || undefined,
    to: to.value || undefined,
  }
  const target = { name: 'alerts', query }
  if (router.resolve(target).fullPath === route.fullPath) init()
  else router.push(target)
}
function reset() {
  router.push('/alerts')
  init()
}
function init() {
  if (route.name !== 'alerts') return
  const q = route.query
  active.value = String(q.active ?? '')
  ack.value = String(q.ack ?? '')
  node.value = String(q.node ?? '')
  rule.value = String(q.rule ?? '')
  from.value = String(q.from ?? '')
  to.value = String(q.to ?? '')
  problem.value = ''
  const returning = route.fullPath === alarms.origin
  cursors.value = returning ? [...alarms.pages] : []
  selected.value = returning ? (alarms.replay?.id ?? 0) : 0
  alarms.origin = ''
  items.value = []
  next.value = null
  version.value++
}
watch(() => route.fullPath, init, { immediate: true })
watch(
  [version, () => twin.alarmVersion, () => twin.data],
  async (_, __, clean) => {
    let stale = false
    clean(() => (stale = true))
    const query = new URLSearchParams({ limit: '20' })
    const q = route.query
    for (const [key, param] of [
      ['ack', 'acknowledged'],
      ['active', 'active'],
      ['node', 'node_id'],
      ['rule', 'rule_id'],
    ]) {
      if (q[key]) query.set(param, String(q[key]))
    }
    if (q.from) query.set('start', String(Date.parse(String(q.from)) / 1000))
    if (q.to) query.set('end', String(Date.parse(String(q.to)) / 1000))
    if (cursors.value.length) query.set('cursor', cursors.value.at(-1)!)
    loading.value = true
    error.value = ''
    try {
      const page = await request<{ items: Incident[]; next_cursor: string | null }>(
        'alerts/history?' + query,
      )
      if (stale) return
      items.value = page.items
      next.value = page.next_cursor
      if (!items.value.some((a) => a.id === selected.value))
        selected.value = items.value[0]?.id ?? 0
    } catch (e) {
      if (!stale) error.value = (e as Error).message
    } finally {
      if (!stale) loading.value = false
    }
  },
  { immediate: true },
)
function flip(forward: boolean) {
  if (forward && next.value) cursors.value.push(next.value)
  else cursors.value.pop()
  selected.value = 0
  version.value++
}
async function confirm() {
  const a = current.value
  if (!a || a.acknowledged || busy.value) return
  busy.value = true
  try {
    await request('alerts/' + a.id + '/ack', 'POST')
    twin.tell('告警已确认')
    version.value++
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <div class="monitor-body">
    <div class="pad">
      <div class="lineup">
        <h1>告警记录</h1>
        <span class="spacer" /><small>{{ loading ? '查询中…' : '按触发时间倒序' }}</small>
      </div>
      <div class="lineup alarm-filters">
        <select v-model="active" aria-label="告警状态">
          <option value="">全部记录</option>
          <option value="true">活动告警</option>
          <option value="false">已恢复 / 已关闭</option>
        </select>
        <select v-model="ack" aria-label="确认状态">
          <option value="">全部确认状态</option>
          <option value="false">待确认</option>
          <option value="true">已确认</option>
        </select>
        <select v-model="node" aria-label="关联实体">
          <option value="">全部实体</option>
          <option v-for="n in twin.data!.nodes" :key="n.node_id" :value="n.node_id">
            {{ twin.index!.label(n.node_id, true) }}
          </option>
          <option v-if="node && !twin.index!.nodes.has(node)" :value="node">已删除测点</option>
        </select>
        <select v-model="rule" aria-label="关联规则">
          <option value="">全部规则</option>
          <option v-for="r in twin.data!.rules" :key="r.rule_id" :value="r.rule_id">
            {{ r.name }}
          </option>
          <option v-if="rule && !Object.hasOwn(twin.data!.rules, rule)" :value="rule">
            已删除规则
          </option>
        </select>
      </div>
      <div class="lineup range alarm-dates">
        <input aria-label="开始时间" type="datetime-local" v-model="from" />至<input
          aria-label="结束时间"
          type="datetime-local"
          v-model="to"
        />
        <button class="btn primary" @click="filter">查询</button
        ><button class="text" @click="reset">重置</button>
      </div>
      <div class="warning" role="alert" v-if="error || problem">
        {{ problem || error }} <button class="text" v-if="error" @click="version++">重试</button>
      </div>
      <section class="card">
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>发生时间</th>
                <th>关联对象</th>
                <th>告警内容</th>
                <th>触发值</th>
                <th>状态</th>
                <th>确认</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="a in items"
                :key="a.id"
                :class="{ highlight: a.id === current?.id }"
                @click="selected = a.id"
              >
                <td>
                  <button class="text">{{ dateTime(a.created) }}</button>
                </td>
                <td>{{ name(a) }}</td>
                <td>{{ a.message }}</td>
                <td>
                  <MeasurementValue
                    v-if="a.sample"
                    :reading="a.sample"
                    :signal="twin.data!.signals[a.node_id!]"
                    exact
                  /><span v-else>—</span>
                </td>
                <td>
                  <span :class="a.active ? 'alarm-count' : 'badge'">{{ status(a) }}</span>
                </td>
                <td>{{ a.acknowledged ? '已确认' : '待确认' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="empty" v-if="!items.length && !loading && !error">当前范围内没有告警记录</p>
        <div class="bar">
          <small>第 {{ cursors.length + 1 }} 页 · 本页 {{ items.length }} 条</small
          ><span class="spacer" /><button
            class="btn"
            :disabled="loading || !cursors.length"
            @click="flip(false)"
          >
            上一页</button
          ><button class="btn" :disabled="loading || !next" @click="flip(true)">下一页</button>
        </div>
      </section>
      <section v-if="current" class="card">
        <div class="bar">
          <h2>触发快照</h2>
          <button class="text" v-if="current.node_id && current.sample" @click="replay">
            回溯趋势
          </button>
          <button
            class="btn primary"
            v-if="!current.acknowledged"
            :disabled="busy || loading"
            @click="confirm"
          >
            确认告警
          </button>
        </div>
        <dl>
          <dt>关联对象</dt>
          <dd>{{ name(current) }}</dd>
          <dt>触发时刻</dt>
          <dd>{{ dateTime(current.created) }}</dd>
          <template v-if="current.rule"
            ><dt>原规则</dt>
            <dd>{{ current.rule.name }} · {{ condition(current.rule) }}</dd></template
          >
          <template v-if="current.sample"
            ><dt>触发值</dt>
            <dd>
              <MeasurementValue
                :reading="current.sample"
                :signal="twin.data!.signals[current.node_id!]"
                exact
                expandable
              />
              · {{ qualities[current.sample.quality] }} ·
              {{ current.sample.source_id }}
            </dd>
            <dt>测量时间</dt>
            <dd>
              {{ current.sample?.source_at == null ? '—' : dateTime(current.sample.source_at) }}
            </dd>
            <dt>采集时间</dt>
            <dd>{{ dateTime(current.sample.collected_at) }}</dd></template
          >
          <template v-if="canAnalyze"
            ><dt>最新读数</dt>
            <dd>
              <MeasurementValue
                :reading="twin.readings.get(current.node_id!)"
                :signal="twin.data!.signals[current.node_id!]"
                expandable
              /></dd
          ></template>
        </dl>
      </section>
    </div>
    <aside class="inspection" v-if="current">
      <div class="bar">
        <h2>告警检查器</h2>
      </div>
      <section>
        <h2>{{ current.message }}</h2>
        <TechnicalInfo
          :key="current.id"
          :fields="{
            '事件 ID': String(current.id),
            '测点 ID': current.node_id,
            '规则 ID': current.rule_id,
          }"
        />
        <dl>
          <dt>事件状态</dt>
          <dd>{{ status(current) }}</dd>
          <dt>确认状态</dt>
          <dd>{{ current.acknowledged ? '已确认' : '待确认' }}</dd>
          <dt>确认时间</dt>
          <dd>{{ current.acknowledged ? when(current.acknowledged_at) : '—' }}</dd>
          <dt>恢复 / 关闭</dt>
          <dd>{{ current.active ? '—' : when(current.recovered_at) }}</dd>
          <template v-if="!current.active"
            ><dt>结束原因</dt>
            <dd>{{ reasons[current.close_reason ?? ''] ?? '未知' }}</dd></template
          >
        </dl>
        <small v-if="current.active"
          >确认仅表示已知悉，事件仍会保持活动，直到条件恢复或配置变更。</small
        >
      </section>
      <section v-if="point || current.rule_id">
        <button
          v-if="point"
          class="btn"
          @click="router.push({ name: 'instances', query: { id: point.node_id } })"
        >
          定位实体
        </button>
        <button
          v-if="canAnalyze"
          class="btn"
          @click="router.push({ name: 'live', query: { id: current.node_id } })"
        >
          实时监控
        </button>
        <button
          v-if="current.rule_id && Object.hasOwn(twin.data!.rules, current.rule_id)"
          class="btn"
          @click="router.push({ name: 'rules', query: { rule: current.rule_id } })"
        >
          查看当前规则
        </button>
        <p class="hint" v-else-if="current.rule_id">原规则已删除</p>
        <button
          v-if="current.rule_id"
          class="text"
          @click="router.push({ name: 'alerts', query: { rule: current.rule_id } })"
        >
          同规则记录
        </button>
      </section>
    </aside>
  </div>
</template>
