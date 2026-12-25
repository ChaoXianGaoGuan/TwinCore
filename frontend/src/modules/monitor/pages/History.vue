<script setup lang="ts">
import { timelineAt, replayAt } from '../../../shared/time.ts'
import TechnicalInfo from '../../../shared/components/TechnicalInfo.vue'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { computed, ref, watch, nextTick, toRefs } from 'vue'
import { useAlarms } from '../../../shared/stores/useAlarms'
import { condition, type Incident } from '../../../shared/alarms'
import Trend from '../components/Trend.vue'
import HistoryDetails from '../components/HistoryDetails.vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { histories } from '../../../shared/model'
import { readingAt } from '../monitor'
import { dateTime, inputSeconds, local, qualities } from '../../../shared/format'
import type { Analysis } from '../useAnalysis'
import { useTrends } from '../useTrends'

const props = defineProps<{ state: Analysis; snapshot?: Incident }>()
defineEmits<{ live: [id: string] }>()
const twin = useTwin(),
  alarmStore = useAlarms()
const { ids, start, end, selected: id, stamp, limits, marks } = toRefs(props.state)
const { points, errors, alarms, warning, version, vObserve, focus } = useTrends(props.state)
defineExpose({ focus })
const from = ref(local(start.value)),
  to = ref(local(end.value)),
  problem = ref('')
const details = ref<HTMLElement>(),
  show = ref(false)
const summary = computed(() => points.get(id.value)?.stats)
const name = (k: string) => twin.index!.label(k)
const signal = (k: string) => twin.data!.signals[k]
const readings = computed(
  () => new Map(ids.value.map((k) => [k, readingAt(points.get(k), stamp.value)])),
)
const reading = (k: string) => readings.value.get(k)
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
function range(a: number, b: number, t = b) {
  if (
    !Number.isFinite(a) ||
    !Number.isFinite(b) ||
    a >= b ||
    Math.max(Math.abs(a), Math.abs(b)) >= 253402300000
  ) {
    problem.value = '请填写有效区间，结束时间须晚于开始时间'
    return
  }
  problem.value = ''
  start.value = a
  end.value = b
  stamp.value = t
  from.value = local(a)
  to.value = local(b)
  version.value++
}
function apply(minutes?: number) {
  const b = minutes ? Math.ceil(Date.now() / 1000) : inputSeconds(to.value, end.value)
  range(minutes ? b - minutes * 60 : inputSeconds(from.value, start.value), b)
}
function shift(direction: number) {
  const delta = (end.value - start.value) * direction
  range(start.value + delta, end.value + delta)
}
function zoom(t: number) {
  const radius = Math.min(300, (end.value - start.value) / 4)
  const a = Math.max(start.value, Math.min(t - radius, end.value - 2 * radius))
  range(a, a + 2 * radius, t)
  focus(id.value)
}
async function openDetails(k: string) {
  id.value = k
  show.value = true
  await nextTick()
  details.value?.scrollIntoView({ block: 'start' })
}
function selectTime(key: string, time: number) {
  id.value = key
  stamp.value = time
}
function locate(t: number) {
  if (!points.has(id.value) || points.get(id.value)?.over_limit) zoom(t)
  else {
    stamp.value = t
    focus(id.value)
  }
}
watch(id, (k) => {
  if (!k) show.value = false
})
</script>
<template>
  <div class="monitor-body">
    <div class="pad">
      <div class="lineup">
        <h1>历史分析</h1>
        <template v-if="snapshot">
          <button
            class="btn"
            @click="range(replayAt(snapshot) - 300, replayAt(snapshot) + 300, replayAt(snapshot))"
          >
            定位前后 5 分钟
          </button>
          <button class="text" @click="$router.push(alarmStore.origin || '/alerts')">
            返回告警记录
          </button>
        </template>
        <b>{{ ids.length }} 个测点</b><span class="spacer" />
        <RouterLink
          v-if="ids.length"
          class="btn"
          :to="{ name: 'pipelines', query: { new: 'dataset', signals: ids, start, end } }"
        >
          构建训练集
        </RouterLink>
        <button class="btn" @click="apply(15)">最近 15 分钟</button>
        <button class="btn" @click="apply(60)">最近 60 分钟</button>
      </div>
      <div class="lineup range">
        <button class="btn" @click="shift(-1)">上一时段</button>
        <input aria-label="开始时间" type="datetime-local" step="any" v-model="from" />至
        <input aria-label="结束时间" type="datetime-local" step="any" v-model="to" />
        <button class="btn primary" @click="apply()">应用</button>
        <button class="btn" @click="shift(1)">下一时段</button>
      </div>
      <div v-if="problem || warning" class="warning">{{ problem || warning }}</div>
      <div class="card">
        <div class="bar">
          <h2>同步趋势</h2>
          <small>{{ dateTime(stamp) }} · 观测时间轴（本地）</small>
        </div>
        <div class="inset">
          <small
            >橙色短线表示质量异常，浅橙色带表示来源故障检测区间，灰蓝色带表示疑似缺采。仅展示已保存记录。</small
          >
        </div>
        <p class="empty" v-if="!ids.length">请在侧栏勾选对比测点</p>
        <section
          class="trace"
          v-for="k in ids"
          :key="k"
          :data-key="k"
          v-observe
          :class="{ focused: id === k }"
          @click="id = k"
        >
          <div class="lineup">
            <button class="text" @click="id = k">{{ name(k) }}</button>
            <span class="spacer" />
            <small v-if="points.has(k)">{{ points.get(k)!.stats.total }} 条</small>
            <strong
              ><MeasurementValue
                v-if="reading(k)?.quality === 'good'"
                :reading="reading(k)"
                :signal="signal(k)"
              /><span v-else>{{ reading(k) ? qualities[reading(k)!.quality] : '—' }}</span></strong
            >
            <button class="text" @click.stop="openDetails(k)">查看明细</button>
          </div>
          <small v-if="signal(k)?.history.mode === 'disabled'"
            >当前未保存历史，仍可查看以往记录。</small
          >
          <p v-if="errors.has(k)" class="warning">{{ errors.get(k) }}，请重新应用时间范围</p>
          <template v-else-if="points.has(k)">
            <p v-if="points.get(k)!.over_limit" class="warning">
              超过 10,000 条，未绘制曲线。可在检查器定位全区间极值，或分页查看明细。
              <button class="btn" @click="zoom((start + end) / 2)">缩小区间</button>
            </p>
            <Trend
              v-else
              :display="signal(k)?.display"
              :rows="points.get(k)!.items"
              :breaks="points.get(k)!.gaps"
              :start="start"
              :end="end"
              :stamp="stamp"
              :label="name(k)"
              :marks="marks ? alarms.filter((a) => a.node_id === k) : []"
              :limits="ruleValues(k)"
              @locate="selectTime(k, $event)"
            />
          </template>
          <small v-else>等待读取…</small>
        </section>
      </div>
      <div v-if="show && id" ref="details">
        <HistoryDetails
          :id="id"
          :name="name(id)"
          :signal="signal(id)"
          :start="start"
          :end="end"
          @locate="locate"
        />
      </div>
    </div>
    <aside class="inspection">
      <div class="bar"><h2>分析检查器</h2></div>
      <section v-if="snapshot">
        <h2>首次触发快照</h2>
        <TechnicalInfo
          :fields="{
            '事件 ID': String(snapshot.id),
            '测点 ID': snapshot.node_id,
            '规则 ID': snapshot.rule_id,
          }"
        />
        <p>告警触发 {{ dateTime(snapshot.created) }}</p>
        <p v-if="snapshot.sample">
          {{ snapshot.sample.quality === 'good' ? '观测时间' : '异常发现' }}
          {{ dateTime(replayAt(snapshot)) }}
        </p>
        <p>{{ snapshot.message }}</p>
        <p v-if="snapshot.rule">{{ condition(snapshot.rule) }}</p>
        <p v-if="snapshot.sample">
          触发值
          <MeasurementValue
            :reading="snapshot.sample"
            :signal="signal(snapshot.node_id!)"
            exact
            expandable
          />
          · {{ qualities[snapshot.sample.quality] }}
        </p>
        <small>快照独立于历史保存策略，不计入曲线统计。</small>
      </section>
      <section v-if="id">
        <h2>{{ name(id) }}</h2>
        <p v-if="signal(id)">保存策略 · {{ histories[signal(id).history.mode] }}</p>
        <template v-if="summary">
          <p>
            全区间 {{ summary.total }} 条 · 有效 {{ summary.good }} · 异常 {{ summary.abnormal }}
          </p>
          <template v-for="key in ['min', 'max'] as const" :key="key">
            <button class="timepick" v-if="summary[key]" @click="zoom(summary[key]!.at)">
              {{ key === 'min' ? '最小值' : '最大值' }}
              <MeasurementValue :reading="summary[key]" :signal="signal(id)" />
              <small>{{ dateTime(summary[key]!.at) }} · 放大定位</small>
            </button>
          </template>
        </template>
        <button class="btn" @click="openDetails(id)">观测明细</button>
        <button v-if="signal(id)" class="btn" @click="$emit('live', id)">返回实时监控</button>
      </section>
      <section>
        <h2>图表设置</h2>
        <label class="check"><input type="checkbox" v-model="marks" />显示告警标记</label>
        <label class="check"><input type="checkbox" v-model="limits" />显示当前规则阈值</label>
        <small>阈值仅供参考，历史规则可能不同。</small>
      </section>
      <section>
        <h2>时间对照</h2>
        <small>点击测点加载并定位，缺口内不沿用旧读数。</small>
        <button class="timepick" v-for="k in ids" :key="k" @click="focus(k)">
          {{ name(k) }} ·
          <MeasurementValue
            v-if="reading(k)?.quality === 'good'"
            :reading="reading(k)"
            :signal="signal(k)"
          /><span v-else>{{ reading(k) ? qualities[reading(k)!.quality] : '—' }}</span>
          <small v-if="reading(k)">{{ dateTime(timelineAt(reading(k)!)) }}</small>
        </button>
      </section>
    </aside>
  </div>
</template>
<style scoped>
.trace {
  min-height: 210px;
}
.lineup {
  flex-wrap: wrap;
}
</style>
