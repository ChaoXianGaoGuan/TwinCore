<script setup lang="ts">
import { computed, ref } from 'vue'
import { local } from '../../../shared/format'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import Panel from '../../../shared/components/Panel.vue'
import { newId, useCommand, key } from '../requests'
import type { Session } from '../types'

const props = defineProps<{ closing?: Session }>()
const emit = defineEmits<{ close: []; saved: [session: Session] }>()
const twin = useTwin()
const { pending, failure, submit } = useCommand()
const id = ref(newId('session')),
  name = ref(''),
  description = ref(''),
  subject = ref(''),
  source = ref('')
const sources = computed(() =>
  Array.from(
    new Set(
      Object.values(twin.data!.signals)
        .map((s) => s.source_id)
        .filter((s) => s !== 'pipeline'),
    ),
  ),
)
const stamp = ref(local(Math.ceil(Date.now() / 1000))),
  interrupted = ref(false),
  metadata = ref('')
function save() {
  submit(async () => {
    const seconds = Date.parse(stamp.value) / 1000
    if (!Number.isFinite(seconds)) throw Error('时间无效')
    if (props.closing) {
      const saved = await request<Session>(
        'sessions/' + key(props.closing.session_id) + '/close',
        'POST',
        {
          ended_at: seconds,
          status: interrupted.value ? 'interrupted' : 'completed',
        },
      )
      emit('saved', saved)
      return
    }
    let context: unknown = {}
    if (metadata.value.trim()) {
      try {
        context = JSON.parse(metadata.value)
      } catch {
        throw Error('上下文请填写有效的 JSON 对象。')
      }
      if (!context || Array.isArray(context) || typeof context !== 'object')
        throw Error('上下文请填写 JSON 对象。')
    }
    const saved = await request<Session>('sessions', 'POST', {
      session_id: id.value.trim(),
      name: name.value.trim(),
      source_id: source.value.trim(),
      subject_id: subject.value || null,
      description: description.value,
      started_at: seconds,
      context,
    })
    emit('saved', saved)
  })
}
</script>
<template>
  <Panel
    :title="closing ? '结束实验会话' : '新建实验会话'"
    :action="closing ? '结束会话' : '创建会话'"
    :danger="!!closing"
    :busy="pending"
    :error="failure"
    @submit="save"
    @close="emit('close')"
  >
    <template v-if="closing">
      <h2>{{ closing.name }}</h2>
      <p>结束后保留全部 {{ closing.capture_count }} 个采集批次，不能继续向此会话归档。</p>
      <label><input v-model="interrupted" type="checkbox" /> 标记为中断结束</label>
    </template>
    <template v-else>
      <label
        >会话名称<input
          v-model.trim="name"
          maxlength="120"
          required
          placeholder="例如 光镊热慢漂实验"
      /></label>
      <label>会话 ID<input v-model.trim="id" maxlength="120" required /></label>
      <label
        >采集来源 ID<input
          list="flow-sources"
          v-model.trim="source"
          maxlength="64"
          required
          placeholder="需与采集程序一致"
      /></label>
      <datalist id="flow-sources"><option v-for="id in sources" :key="id" :value="id" /></datalist>
      <label
        >关联实验对象<select v-model="subject">
          <option value="">不关联</option>
          <option v-for="n in twin.data!.nodes" :key="n.node_id" :value="n.node_id">
            {{ twin.index!.label(n.node_id, true) }}
          </option>
        </select></label
      >
      <label>实验说明<textarea v-model="description" maxlength="2000" rows="2" /></label>
      <label
        >实验上下文（可选）<textarea
          v-model="metadata"
          rows="3"
          placeholder='JSON 对象，如 {"calibration":"v1"}'
        />
      </label>
    </template>
    <label
      >{{ closing ? '结束' : '开始' }}时间 · 本地<input
        type="datetime-local"
        v-model="stamp"
        required
        step="1"
    /></label>
  </Panel>
</template>
