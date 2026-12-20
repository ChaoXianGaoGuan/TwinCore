<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useAlarms } from '../../../shared/stores/useAlarms'
import { condition, type Alarm } from '../../../shared/alarms'
import { useRoute } from 'vue-router'
import Trend from '../components/Trend.vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import type { Reading } from '../../../shared/model'
import { histories } from '../../../shared/model'
import { atTime, stats } from '../monitor'
import { dateTime, local, qualities, value } from '../../../shared/format'
import type { Page } from '../../../shared/api/page'
const props = defineProps<{ ids: string[]; visible: boolean }>()
defineEmits<{ live: [id: string] }>()
const twin = useTwin()
const selected = ref(''),
  limits = ref(true),
  marks = ref(true),
  problem = ref(''),
  loading = ref(false)
const end = ref(Math.ceil(Date.now() / 1000)),
  start = ref(end.value - 900),
  stamp = ref(end.value)
const from = ref(local(start.value)),
  to = ref(local(end.value))
const version = ref(0)
let rolling = 15
const route = useRoute()
const eventTime = Number(route.query.at)
const eventId = route.query.event
const alarmStore = useAlarms()
const snapshot =
  String(alarmStore.replay?.id) === eventId && alarmStore.replay?.created === eventTime
    ? alarmStore.replay
    : undefined
function around() {
  rolling = 0
  start.value = eventTime - 300
  end.value = eventTime + 300
  stamp.value = eventTime
  from.value = local(start.value)
  to.value = local(end.value)
  problem.value = ''
  version.value++
}
const replay = !!eventId && Number.isFinite(eventTime) && eventTime > 0 && eventTime < 253402300000
if (replay) around()
watch(
  () => props.visible,
  (visible) => {
    if (visible && rolling) apply(rolling)
  },
)
function apply(minutes?: number) {
  const b = minutes ? Math.ceil(Date.now() / 1000) : Date.parse(to.value) / 1000
  const a = minutes ? b - 60 * minutes : Date.parse(from.value) / 1000
  if (!Number.isFinite(a) || !Number.isFinite(b) || a >= b) {
    problem.value = '请填写有效区间，结束时间须晚于开始时间'
    return
  }
  rolling = minutes ?? 0
  start.value = a
  end.value = b
  stamp.value = b
  from.value = local(a)
  to.value = local(b)
  problem.value = ''
  version.value++
}
const points = shallowRef(new Map<string, Page<Reading>>()),
  errors = ref(new Set<string>()),
  alarms = shallowRef<Alarm[]>([]),
  warning = ref('')
const id = computed(() => (props.ids.includes(selected.value) ? selected.value : props.ids[0]))
const rows = computed(() => points.value.get(id.value)?.items ?? [])
const summary = computed(() => stats(rows.value))
const name = (k: string) => twin.index?.nodes.get(k)?.name ?? '已删除 · ' + k
const signal = (k: string) => twin.data!.signals[k]
const ruleValues = (k: string) =>
  limits.value
    ? [
        ...new Set(
          Object.values(twin.data!.rules).flatMap((r) =>
            r.node_id === k && r.enabled && typeof r.threshold === 'number' ? [r.threshold] : [],
          ),
        ),
      ]
    : []
function locate(key: string, time: number) {
  stamp.value = time
  selected.value = key
}
const rowLimit = ref(50)
watch(id, () => (rowLimit.value = 50))
watch(
  [() => props.ids.slice(), version],
  async ([list], _, cleanup) => {
    let stale = false
    cleanup(() => (stale = true))
    points.value = new Map()
    errors.value.clear()
    warning.value = ''
    alarms.value = []
    rowLimit.value = 50
    loading.value = !!list.length
    if (!list.length) return
    const range = '?start=' + start.value + '&end=' + end.value
    const queue = list.slice()
    async function worker() {
      while (queue.length && !stale) {
        const key = queue.shift()!
        try {
          const result = await request<Page<Reading>>(
            'signals/' + encodeURIComponent(key) + '/history/range' + range,
          )
          if (!stale) points.value = new Map(points.value).set(key, result)
        } catch {
          if (!stale) errors.value.add(key)
        }
      }
    }
    async function loadMarks() {
      try {
        const result = await request<Page<Alarm>>('alerts/range' + range)
        if (!stale) {
          alarms.value = result.items
          if (result.truncated) warning.value = '仅显示区间内最近 10000 条告警标记'
        }
      } catch {
        if (!stale) warning.value = '告警标记读取失败'
      }
    }
    await Promise.all([loadMarks(), worker(), worker(), worker()])
    if (!stale) loading.value = false
  },
  { immediate: true },
)
</script>
<template>
  <div class="monitor-body">
    <div class="pad">
      <div class="lineup">
        <h1>历史分析</h1>
        <button class="btn" v-if="replay" @click="around">触发前后 5 分钟</button>
        <button class="text" v-if="replay" @click="$router.push(alarmStore.origin || '/alerts')">
          返回告警记录
        </button>
        <b>{{ ids.length }} 个测点</b><span class="spacer" /><button class="btn" @click="apply(15)">
          最近 15 分钟</button
        ><button class="btn" @click="apply(60)">最近 60 分钟</button>
      </div>
      <div class="lineup range">
        <input aria-label="开始时间" type="datetime-local" step="1" v-model="from" />至<input
          aria-label="结束时间"
          type="datetime-local"
          step="1"
          v-model="to"
        /><button class="btn primary" @click="apply()">应用</button>
      </div>
      <div v-if="problem || warning" class="warning">{{ problem || warning }}</div>
      <div class="card">
        <div class="bar">
          <h2>同步趋势</h2>
          <small>{{ loading ? '读取中…' : dateTime(stamp) }}</small>
        </div>
        <p class="empty" v-if="!ids.length">请在侧栏勾选对比测点</p>
        <section
          class="trace"
          v-for="k in ids"
          :key="k"
          :class="{ focused: id === k }"
          @click="selected = k"
        >
          <div class="lineup">
            <button class="text" @click="selected = k">{{ name(k) }}</button
            ><small>{{ signal(k)?.unit }}</small
            ><span class="spacer" />
            <small v-if="points.has(k)">{{ points.get(k)!.items.length }} 条</small>
            <strong>{{ value(atTime(points.get(k)?.items ?? [], stamp)) }}</strong>
          </div>
          <p v-if="errors.has(k)" class="warning">读取失败，请重新应用时间范围</p>
          <template v-else-if="points.has(k)">
            <p v-if="points.get(k)!.truncated" class="warning">
              仅显示最近 10000 条，统计和对照仅覆盖这些记录，请缩小区间。
            </p>
            <Trend
              :rows="points.get(k)!.items"
              :start="start"
              :end="end"
              :stamp="stamp"
              :label="name(k)"
              :marks="marks ? alarms.filter((a) => a.node_id === k) : []"
              :limits="ruleValues(k)"
              @locate="locate(k, $event)"
            />
          </template>
        </section>
        <div class="inset">
          <small>本地时间 · 单击曲线定位观测，橙色短线表示异常质量。只展示已保存记录。</small>
        </div>
      </div>
      <section class="card" v-if="rows.length">
        <div class="bar">
          <h2>{{ name(id) }} · 观测明细</h2>
          <small>采集时间倒序</small>
        </div>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>采集时间</th>
                <th>读数</th>
                <th>质量</th>
                <th>来源</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(r, i) in rows.slice(-rowLimit).reverse()" :key="i">
                <td>
                  <button class="text" @click="stamp = r.collected_at">
                    {{ dateTime(r.collected_at) }}
                  </button>
                </td>
                <td>{{ value(r) }} {{ signal(id)?.unit }}</td>
                <td>{{ qualities[r.quality] }}{{ r.late ? ' · 迟到' : '' }}</td>
                <td>{{ r.source_id }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <button class="btn" v-if="rows.length > rowLimit" @click="rowLimit += 50">显示更多</button>
      </section>
    </div>
    <aside class="inspection">
      <div class="bar"><h2>分析检查器</h2></div>
      <section v-if="replay">
        <h2>首次触发快照 · #{{ eventId }}</h2>
        <p>{{ dateTime(eventTime) }}</p>
        <template v-if="snapshot"
          ><p>{{ snapshot.message }}</p>
          <p v-if="snapshot.rule">{{ condition(snapshot.rule) }}</p>
          <p v-if="snapshot.sample">
            触发值 {{ value(snapshot.sample) }} · {{ qualities[snapshot.sample.quality] }}
          </p>
        </template>
        <small>快照独立于历史保存策略，不计入曲线统计。</small>
      </section>
      <section v-if="id && signal(id)">
        <h2>{{ name(id) }}</h2>
        <dl>
          <dt>保存策略</dt>
          <dd>{{ histories[signal(id).history.mode] }}</dd>
          <template v-if="summary"
            ><dt>有效数值</dt>
            <dd>{{ summary.count }} 条</dd>
            <dt>最小值</dt>
            <dd>{{ summary.min }} {{ signal(id).unit }}</dd>
            <dt>最大值</dt>
            <dd>{{ summary.max }} {{ signal(id).unit }}</dd></template
          >
        </dl>
        <button class="btn" @click="$emit('live', id)">返回实时监控</button>
      </section>
      <section>
        <h2>图表设置</h2>
        <label class="check"><input type="checkbox" v-model="marks" />显示告警标记</label
        ><label class="check"><input type="checkbox" v-model="limits" />显示当前规则阈值</label
        ><small>阈值仅供参考，历史规则可能不同。</small>
      </section>
      <section>
        <h2>时间对照</h2>
        <small>光标时刻及之前的最后一条记录</small>
        <button class="timepick" v-for="k in ids" :key="k" @click="selected = k">
          {{ name(k) }} · {{ value(atTime(points.get(k)?.items ?? [], stamp)) }} {{ signal(k)?.unit }}
          <small v-if="atTime(points.get(k)?.items ?? [], stamp)">{{
            dateTime(atTime(points.get(k)!.items, stamp)!.collected_at)
          }}</small>
        </button>
      </section>
    </aside>
  </div>
</template>
