<script setup lang="ts">
import { computed, ref } from 'vue'
import Panel from '../../../shared/components/Panel.vue'
import { request } from '../../../shared/api/api'
import { specLabel } from '../../../shared/dataSpec'
import { useTwin } from '../../../shared/stores/useTwin'
import type { Algorithm } from '../types'
import { displayVersion } from '../graph'
import { key, useCommand } from '../requests'
const props = defineProps<{ algorithm: Algorithm }>()
defineEmits<{ close: [] }>()
const twin = useTwin()
const { pending, failure, submit } = useCommand()
const inputs = ref(
  Object.entries(props.algorithm.inputs).map(([name, spec]) => ({
    spec,
    name,
    value: spec.dtype === 'bool' ? 'true' : '',
  })),
)
const result = ref<string>()
const available = computed(() =>
  Array.from(twin.readings.entries()).flatMap(([id, r]) =>
    r.quality === 'good' && r.value && typeof r.value === 'object'
      ? [{ id, resource: r.value }]
      : [],
  ),
)
function test() {
  result.value = undefined
  submit(async () => {
    const params = Object.fromEntries(
      inputs.value.map(({ spec, name, value }) => {
        if (spec.shape.length) {
          const match = available.value.find((s) => s.id === value)
          if (!match) throw Error('请选择 ' + name + ' 的有效数组观测')
          return [name, match.resource]
        }
        if (spec.dtype === 'bool') return [name, value === 'true']
        if (spec.dtype === 'string') return [name, value]
        if (value === '' || !Number.isFinite(Number(value)))
          throw Error('请输入 ' + name + ' 的有效数值')
        return [name, Number(value)]
      }),
    )
    const a = props.algorithm
    const data = await request<{ outputs: unknown }>(
      'algorithms/' + key(a.id) + '/' + key(a.version) + '/test',
      'POST',
      { inputs: params },
      undefined,
      (5 + a.timeout_s) * 1000,
    )
    result.value = JSON.stringify(
      data.outputs,
      (k, v) => (k === 'data_b64' ? '（二进制内容已省略）' : v),
      2,
    )
  })
}
</script>
<template>
  <Panel
    title="测试算法"
    action="调用算法"
    :busy="pending"
    :error="failure"
    @close="$emit('close')"
    @submit="test"
  >
    <h2>{{ algorithm.name }} · {{ displayVersion(algorithm.version) }}</h2>
    <p class="flow-info">
      将向 {{ algorithm.endpoint }} 提交本次输入。数组使用所选测点的当前有效观测。
    </p>
    <label v-for="p in inputs" :key="p.name">
      {{ p.name }} · {{ specLabel(p.spec) }}
      <select v-if="p.spec.shape.length" v-model="p.value" required>
        <option disabled value="">选择类型和形状匹配的数组</option>
        <option
          v-for="m in available.filter(
            (s) =>
              s.resource.dtype === p.spec.dtype &&
              String(s.resource.shape) === String(p.spec.shape),
          )"
          :key="m.id"
          :value="m.id"
        >
          {{ twin.index!.label(m.id, true) }}
        </option>
      </select>
      <select v-else-if="p.spec.dtype === 'bool'" v-model="p.value">
        <option>true</option>
        <option>false</option>
      </select>
      <input
        v-else
        v-model="p.value"
        required
        :type="p.spec.dtype === 'string' ? 'text' : 'number'"
        step="any"
      />
    </label>
    <div v-if="result" role="status">
      <h3>上次测试结果</h3>
      <pre>{{ result }}</pre>
    </div>
  </Panel>
</template>
