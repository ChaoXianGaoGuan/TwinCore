<script setup lang="ts">
import { ref } from 'vue'
import { FileInput, Plus, Trash2 } from 'lucide-vue-next'
import Panel from '../../../shared/components/Panel.vue'
import SpecEditor from '../../../shared/components/SpecEditor.vue'
import { parseSpec, specFields, type SpecFields } from '../../../shared/dataSpec'
import { request } from '../../../shared/api/api'
import type { Algorithm, Ports } from '../types'
import { useCommand } from '../requests'
import { parseRegistration } from '../registration'

const props = defineProps<{ previous?: Algorithm; ports: number[] }>()
const emit = defineEmits<{ close: []; saved: [item: Algorithm] }>()
const prior = props.previous
const id = ref(prior?.id || ''),
  name = ref(prior?.name || ''),
  description = ref(prior?.description || '')
const endpoint = ref(prior?.endpoint || 'http://127.0.0.1:' + (props.ports[0] || 9000) + '/predict')
const timeout = ref(prior?.timeout_s || 5),
  version = ref(prior ? '' : '1.0')
const { pending, failure, submit } = useCommand()
type Port = { name: string; spec: SpecFields }
const rows = (source?: Ports): Port[] =>
  Object.entries(source || {}).map(([name, s]) => ({ name, spec: specFields(s) }))
const sides = [
  ['inputs', '输入'],
  ['outputs', '输出'],
] as const
const groups = ref({ inputs: rows(prior?.inputs), outputs: rows(prior?.outputs) })
const picker = ref<HTMLInputElement>(),
  loaded = ref('')
for (const [side] of sides)
  if (!groups.value[side].length)
    groups.value[side].push({
      name: side === 'inputs' ? 'x' : 'value',
      spec: specFields(),
    })
function parsePorts(ports: Port[], label: string) {
  const names = ports.map((p) => p.name.trim())
  if (new Set(names).size !== names.length) throw Error(label + '端口名称重复')
  return Object.fromEntries(ports.map((p, i) => [names[i], parseSpec(p.spec)]))
}
function importFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  submit(async () => {
    if (file.size > 256 * 1024) throw Error('注册文件上限 256 KiB，请选择 registration.json。')
    const spec = parseRegistration(await file.text(), props.ports, prior?.id)
    id.value = spec.id
    name.value = spec.name
    version.value = spec.version
    description.value = spec.description
    endpoint.value = spec.endpoint
    timeout.value = spec.timeout_s
    groups.value = { inputs: rows(spec.inputs), outputs: rows(spec.outputs) }
    loaded.value = file.name
  })
}
function save() {
  submit(async () => {
    if (!props.ports.length) throw Error('当前工作台未设置允许的算法端口。')
    if (prior?.version === version.value) throw Error('请使用新的算法版本号。')
    const saved = await request<Algorithm>('algorithms', 'POST', {
      id: id.value.trim(),
      name: name.value.trim(),
      description: description.value.trim(),
      version: version.value.trim(),
      endpoint: endpoint.value.trim(),
      timeout_s: timeout.value,
      inputs: parsePorts(groups.value.inputs, '输入'),
      outputs: parsePorts(groups.value.outputs, '输出'),
    })
    emit('saved', saved)
  })
}
</script>
<template>
  <Panel
    :title="prior ? '注册新版本' : '注册算法'"
    action="注册版本"
    :busy="pending"
    :error="failure"
    @close="emit('close')"
    @submit="save"
  >
    <div class="registration-picker">
      <input
        ref="picker"
        type="file"
        hidden
        accept=".json,application/json"
        aria-label="算法注册文件"
        @change="importFile"
      />
      <button type="button" class="btn" :disabled="pending" @click="picker?.click()">
        <FileInput />导入注册文件
      </button>
      <small v-if="loaded" role="status">已读取 {{ loaded }}，核对后点击「注册版本」。</small>
      <small v-else>可选择 registration.json 填入表单，模型权重由算法服务保管。</small>
    </div>
    <label
      >算法名称<input required v-model.trim="name" maxlength="120" placeholder="例如 光斑特征分析"
    /></label>
    <div class="fields">
      <label
        >算法 ID<input
          required
          :disabled="!!prior"
          v-model.trim="id"
          pattern="[a-zA-Z][a-zA-Z0-9_\-]{0,63}"
          title="字母开头，可包含数字、下划线和短横线"
          placeholder="spots"
      /></label>
      <label
        >版本号<input required v-model.trim="version" maxlength="48" placeholder="如 1.1"
      /></label>
    </div>
    <label>本机服务地址<input required v-model.trim="endpoint" type="url" maxlength="512" /></label>
    <p class="hint">
      仅允许 http://127.0.0.1 和已配置端口 {{ ports.join('、') || '（无）' }}。注册后版本不可修改。
    </p>
    <label
      >调用超时（秒）<input
        type="number"
        min="0.1"
        max="30"
        step="any"
        required
        v-model.number="timeout"
    /></label>
    <label>说明<textarea rows="2" maxlength="2000" v-model="description" /></label>
    <template v-for="[side, label] in sides" :key="side">
      <h3>{{ label }}端口</h3>
      <div class="prop-row" v-for="(p, i) in groups[side]" :key="i">
        <div class="flow-line">
          <strong>{{ label }} {{ i + 1 }}</strong
          ><span class="spacer" />
          <button
            type="button"
            class="icon-btn remove"
            :aria-label="'移除' + label + (i + 1)"
            :disabled="groups[side].length <= 1"
            @click="groups[side].splice(i, 1)"
          >
            <Trash2 />
          </button>
        </div>
        <label
          >端口名<input
            required
            v-model.trim="p.name"
            pattern="[a-zA-Z][a-zA-Z0-9_\-]{0,63}"
            title="以字母开头，请使用接口约定的字段名"
        /></label>
        <SpecEditor v-model="p.spec" />
      </div>
      <button
        type="button"
        class="btn add-port"
        :disabled="groups[side].length >= 128"
        @click="groups[side].push({ name: '', spec: specFields() })"
      >
        <Plus />添加{{ label }}
      </button>
    </template>
  </Panel>
</template>
<style scoped>
.add-port {
  margin-top: 10px;
}
.registration-picker {
  display: flex;
  gap: 12px;
  align-items: center;
  margin-bottom: 12px;
}
.registration-picker small {
  overflow-wrap: anywhere;
}
.registration-picker [hidden] {
  display: none;
}
</style>
