<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bell, SlidersHorizontal, PanelLeft } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { useAlarms } from '../../../shared/stores/useAlarms'
import EntityTree from '../../../shared/components/EntityTree.vue'
import { branchPoints } from '../../../shared/entityTree'
import Records from './Records.vue'
import Rules from './Rules.vue'
const route = useRoute(),
  router = useRouter(),
  twin = useTwin(),
  alerts = useAlarms()
const rules = computed(() => route.name === 'rules')
const mobile = ref(false)
const index = computed(() => twin.index!)
const points = computed(() =>
  [...index.value.nodes.values()].filter(
    (n) =>
      Object.hasOwn(twin.data!.signals, n.node_id) &&
      !['waveform', 'array'].includes(twin.data!.signals[n.node_id].value_type),
  ),
)
const scope = ref('')
const ids = computed(() => points.value.map((n) => n.node_id))
const groups = computed(() => branchPoints(index.value, ids.value))
const allowed = computed(() => groups.value.get(scope.value) ?? points.value.map((n) => n.node_id))
const modes = [
  ['', '全部记录'],
  ['true', '活动告警'],
  ['false', '已恢复 / 已关闭'],
]
function pick(id: string) {
  if (rules.value) scope.value = id
  else
    router.push({
      name: 'alerts',
      query: { ...route.query, active: id || undefined, event: undefined },
    })
  mobile.value = false
}
watch(
  () => route.fullPath,
  () => {
    scope.value = typeof route.query.node === 'string' ? route.query.node : ''
    mobile.value = false
  },
  { immediate: true },
)
</script>
<template>
  <main class="alarm-page">
    <div v-if="mobile" class="shade" @click="mobile = false" />
    <EntityTree
      v-if="rules"
      :class="{ visible: mobile }"
      :index="index"
      :signals="twin.data!.signals"
      :focus="scope"
      :candidates="ids"
      @pick="pick"
    >
      <template #header
        ><strong>规则范围</strong><button class="text" @click="pick('')">全部测点</button></template
      >
      <template #footer>{{ points.length }} 个标量测点</template>
    </EntityTree>
    <aside v-else class="tree" :class="{ visible: mobile }">
      <div class="bar"><strong>告警状态</strong></div>
      <nav>
        <button
          v-for="[key, label] in modes"
          :key="key"
          class="type-choice"
          :class="{ picked: key === (route.query.active || '') }"
          @click="pick(key)"
        >
          {{ label
          }}<small v-if="key === 'true'">{{
            alerts.alarmError ? '—' : alerts.active.length
          }}</small>
        </button>
        <h3>快速筛选</h3>
        <button
          class="type-choice"
          @click="router.push({ name: 'alerts', query: { ack: 'false' } })"
        >
          全部待确认
        </button>
      </nav>
      <div class="tree-foot">活动告警含系统与采集故障</div>
    </aside>
    <div class="workspace">
      <div class="tabs">
        <button class="toggle" aria-label="打开告警侧栏" @click="mobile = true">
          <PanelLeft />
        </button>
        <button :class="{ active: !rules }" @click="router.push('/alerts')">
          <Bell />告警记录
        </button>
        <button :class="{ active: rules }" @click="router.push('/rules')">
          <SlidersHorizontal />告警规则
        </button>
      </div>
      <div class="warning" v-if="!twin.connected || twin.error">
        实时同步已中断，请核对连接状态。
      </div>
      <Rules v-if="rules" :ids="allowed" :key="route.fullPath" @reset="pick('')" />
      <Records v-else />
    </div>
  </main>
</template>
