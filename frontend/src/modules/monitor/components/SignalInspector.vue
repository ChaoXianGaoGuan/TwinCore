<script setup lang="ts">
import DisplaySettings from './DisplaySettings.vue'
import MeasurementValue from '../../../shared/components/MeasurementValue.vue'
import { useRouter } from 'vue-router'
import { ref } from 'vue'
import { condition } from '../../../shared/alarms'
import type { activeRules } from '../pointDisplay'
import { histories, type Entity, type Reading, type Signal } from '../../../shared/model'
import { dateTime, kinds, qualities } from '../../../shared/format'
import { isScalar, origins, valueUnit } from '../../../shared/dataSpec'

const rulePanel = ref<HTMLElement>()
function focusRules() {
  rulePanel.value?.focus({ preventScroll: true })
  rulePanel.value?.scrollIntoView({ block: 'nearest' })
}
defineExpose({ focusRules })
defineProps<{
  rules: ReturnType<typeof activeRules>
  current: Entity
  parentName: string
  signal: Signal
  reading?: Reading
}>()
const emit = defineEmits<{ sample: []; curve: []; analyze: [] }>()
const router = useRouter()
</script>

<template>
  <aside class="inspection">
    <div class="bar"><h2>测点检查器</h2></div>
    <section>
      <h2>{{ current.name }}</h2>
      <small>{{ parentName }}</small>
      <div class="metric">
        <MeasurementValue :reading="reading" :signal="signal" expandable />
      </div>
      <DisplaySettings
        v-if="signal.value_type === 'number'"
        :key="current.node_id"
        :id="current.node_id"
        :signal="signal"
        :reading="reading"
      />
      <div v-if="signal.value_type === 'waveform'" class="hint">波形仅支持目录发现</div>
    </section>
    <section
      v-if="rules.length"
      ref="rulePanel"
      tabindex="-1"
      class="rule-panel"
      aria-label="活动规则告警"
    >
      <h2>活动规则告警 · {{ rules.length }}</h2>
      <p v-if="reading?.quality !== 'good'" class="hint">待有效数据复核</p>
      <div v-for="{ alarm, rule, name } in rules" :key="alarm.id">
        <strong>{{ name }}</strong>
        <p v-if="rule">
          {{ condition(rule) }}
          {{ typeof rule.threshold === 'number' ? valueUnit(signal.unit) : '' }}
        </p>
        <small
          >{{ dateTime(alarm.created) }} · {{ alarm.acknowledged ? '已确认' : '待确认' }}</small
        >
      </div>
    </section>
    <section>
      <dl>
        <dt>数据类型</dt>
        <dd>{{ kinds[signal.value_type] }}</dd>
        <dt>采样来源</dt>
        <dd>
          {{
            signal.source_id === 'manual'
              ? '手工录入'
              : signal.source_id === 'pipeline'
                ? '流程计算'
                : signal.source_id
          }}
        </dd>
        <template v-if="signal.origin">
          <dt>产生方式</dt>
          <dd>{{ origins[signal.origin] }}</dd>
        </template>
        <dt>数据质量</dt>
        <dd>{{ reading ? qualities[reading.quality] : '—' }}</dd>
        <dt>测量时间</dt>
        <dd>{{ reading?.source_at == null ? '—' : dateTime(reading.source_at) }}</dd>
        <dt>采集时间</dt>
        <dd>{{ reading ? dateTime(reading.collected_at) : '—' }}</dd>
        <dt>历史保存</dt>
        <dd>{{ histories[signal.history.mode] }}</dd>
      </dl>
      <button
        v-if="signal.source_id === 'manual' && isScalar(signal)"
        class="btn primary"
        @click="emit('sample')"
      >
        录入观测值
      </button>
      <RouterLink
        v-if="reading?.capture_id"
        class="btn"
        :to="{ name: 'experiments', query: { capture: reading.capture_id } }"
      >
        查看采集批次
      </RouterLink>
      <button v-if="isScalar(signal)" class="btn" @click="emit('curve')">查看实时曲线</button>
      <button v-if="isScalar(signal)" class="btn" @click="emit('analyze')">分析当前测点</button>
      <button
        class="text"
        @click="router.push({ name: 'instances', query: { id: current.node_id } })"
      >
        查看实例
      </button>
      <button
        v-if="isScalar(signal)"
        class="text"
        @click="router.push({ name: 'rules', query: { node: current.node_id } })"
      >
        告警规则
      </button>
      <button
        class="text"
        @click="router.push({ name: 'alerts', query: { node: current.node_id } })"
      >
        告警记录
      </button>
    </section>
  </aside>
</template>
