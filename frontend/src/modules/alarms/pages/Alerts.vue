<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bell, SlidersHorizontal, PanelLeft, Activity, ChevronRight, Search } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { useAlarms } from '../../../shared/stores/useAlarms'
import Records from './Records.vue'
import Rules from './Rules.vue'
const route = useRoute(),
  router = useRouter(),
  twin = useTwin(),
  alerts = useAlarms()
const rules = computed(() => route.name === 'rules')
const mobile = ref(false),
  filter = ref('')
const index = computed(() => twin.index!)
const points = computed(() =>
  [...index.value.nodes.values()].filter(
    (n) =>
      Object.hasOwn(twin.data!.signals, n.node_id) &&
      twin.data!.signals[n.node_id].value_type !== 'waveform',
  ),
)
const scope = ref('')
const groups = computed(() => {
  const map = new Map<string, string[]>()
  for (const n of points.value)
    for (const parent of index.value.path(n)) {
      const id = parent.node_id
      if (!map.has(id)) map.set(id, [])
      map.get(id)!.push(n.node_id)
    }
  return map
})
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
    filter.value = ''
  },
  { immediate: true },
)
</script>
<template>
  <main class="alarm-page">
    <div v-if="mobile" class="shade" @click="mobile = false" />
    <aside class="tree" :class="{ visible: mobile }">
      <div class="bar">
        <strong>{{ rules ? '规则范围' : '告警状态' }}</strong
        ><button v-if="rules" class="text" @click="pick('')">全部测点</button>
      </div>
      <template v-if="rules">
        <div class="search"><Search /><input v-model="filter" placeholder="搜索实体或测点" /></div>
        <nav>
          <button
            class="type-choice"
            v-for="[id, ids] in [...groups].filter(([key]) =>
              index.nodes.get(key)?.name.includes(filter),
            )"
            :key="id"
            :style="{ paddingLeft: index.path(index.nodes.get(id)!).length * 10 + 'px' }"
            :class="{ picked: scope === id }"
            @click="pick(id)"
          >
            <Activity v-if="Object.hasOwn(twin.data!.signals, id)" /><ChevronRight v-else />{{
              index.shortLabel(id)
            }}<small>{{ ids.length }}</small>
          </button>
        </nav>
      </template>
      <nav v-else>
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
      <div class="tree-foot">
        {{ rules ? points.length + ' 个标量测点' : '活动告警含系统与采集故障' }}
      </div>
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
