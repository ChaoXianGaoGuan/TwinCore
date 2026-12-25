<script setup lang="ts">
import { ref, watch } from 'vue'
import { Camera, FlaskConical } from 'lucide-vue-next'
import { request } from '../../../shared/api/api'
import Panel from '../../../shared/components/Panel.vue'
import type { Batch, Demo } from '../types'
import { useCommand } from '../requests'
const props = defineProps<{ status: Demo }>()
const emit = defineEmits<{ recorded: [capture: Batch] }>()
const kind = ref('fast_loop'),
  advance = ref(5),
  preset = ref('')
const { pending, failure, submit } = useCommand()
const switching = ref(false)
watch(
  () => props.status.preset,
  (v) => (preset.value = v),
  { immediate: true },
)
function send(reset: boolean) {
  submit(async () => {
    const body = reset ? { preset: preset.value } : { kind: kind.value, advance_s: advance.value }
    if (!reset && (!Number.isFinite(advance.value) || advance.value < 0 || advance.value > 20))
      throw Error('推进时间为 0 到 20 秒。')
    const result = await request<Batch>(
      'optical-demo/' + (reset ? 'session' : 'capture'),
      'POST',
      body,
      undefined,
      60000,
    )
    switching.value = false
    emit('recorded', result)
  })
}
function togglePanel(show: boolean) {
  failure.value = ''
  switching.value = show
}
</script>
<template>
  <section class="demo">
    <div class="flow-line">
      <FlaskConical :size="18" />
      <strong>{{ status.preset_name }}</strong>
      <span class="tag">{{ status.array }} · {{ Number(status.t_s).toFixed(2) }} s</span>
      <button
        class="text"
        :disabled="pending"
        @click="
          $router.push({
            name: 'experiments',
            query: { session: status.session_id, capture: status.latest_capture_id },
          })
        "
      >
        当前会话
      </button>
      <button class="text" :disabled="pending" @click="togglePanel(true)">切换场景</button>
    </div>
    <div class="flow-line">
      <select class="flow-field" aria-label="仿真采集方式" v-model="kind" :disabled="pending">
        <option value="fast_loop">快环 · CCD</option>
        <option value="fluorescence">慢环 · 荧光</option>
        <option value="ramsey">Ramsey</option>
      </select>
      <label class="flow-line"
        >推进<input
          class="flow-field"
          type="number"
          min="0"
          max="20"
          step="any"
          aria-label="仿真推进时间"
          v-model.number="advance"
          :disabled="pending"
        />秒</label
      >
      <button class="btn primary" @click="send(false)" :disabled="pending || !status.active">
        <Camera />{{ pending ? '采集中…' : '仿真采集' }}
      </button>
    </div>
    <div class="note">
      隔离仿真机 · 已执行 {{ status.action_count }} /
      {{ status.max_actions }} 次操作。采集会推进虚拟时钟，并可触发已启用的流程。
    </div>
    <p v-if="failure && !switching" role="alert">{{ failure }}</p>
    <Panel
      v-if="switching"
      title="切换仿真场景"
      action="新建仿真会话"
      :error="failure"
      :busy="pending"
      @submit="send(true)"
      @close="togglePanel(false)"
    >
      <label
        >仿真预设<select required v-model="preset">
          <option v-for="(name, id) in status.presets" :key="id" :value="id">{{ name }}</option>
        </select></label
      >
      <p class="flow-info flow-warn">
        将结束当前仿真会话，重置虚拟时间并采集新场景的第一帧。原会话的归档保留。
      </p>
    </Panel>
  </section>
</template>
<style scoped>
.demo {
  background: #e7f6f3;
  border: 1px solid #b8dfd7;
  border-radius: 9px;
  padding: 12px 16px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  justify-content: space-between;
  color: #075b55;
}
.demo .flow-line {
  font-size: 13px;
}
.demo .flow-field {
  min-width: 60px;
  width: auto;
  flex: none;
}
.demo select.flow-field {
  max-width: 180px;
}
.demo input.flow-field {
  width: 62px;
}
.note {
  color: #396d67;
  width: 100%;
  font-size: 12px;
}
</style>
