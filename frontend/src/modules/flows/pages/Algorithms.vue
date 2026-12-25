<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Cpu, Plus, Play, Workflow, Search, RefreshCw } from 'lucide-vue-next'
import { specLabel } from '../../../shared/dataSpec'
import { displayVersion } from '../graph'
import { queryId, useEndpoint } from '../requests'
import type { Algorithm, Algorithms } from '../types'
import AlgorithmForm from '../components/AlgorithmForm.vue'
import AlgorithmTest from '../components/AlgorithmTest.vue'
const route = useRoute(),
  router = useRouter()
const { data, error, reload, loading } = useEndpoint<Algorithms>('algorithms')
const search = ref('')
const filtered = computed(
  () =>
    data.value?.items.filter((s) =>
      [s.name, s.id, s.version].join(' ').toLowerCase().includes(search.value.trim().toLowerCase()),
    ) || [],
)
const selected = computed(() => {
  const id = queryId(route.query.id),
    version = queryId(route.query.version)
  return id
    ? data.value?.items.find((s) => s.id === id && (!version || s.version === version))
    : filtered.value[0]
})
const panel = ref<'new' | 'version' | 'test'>()
function open(a: Algorithm) {
  router.push({ query: { id: a.id, version: a.version } })
}
async function saved(a: Algorithm) {
  panel.value = undefined
  search.value = ''
  await reload()
  open(a)
}
const sides = [
  ['inputs', '输入参数'],
  ['outputs', '输出结果'],
] as const
const requestExample = { model_id: 'linear', version: '1.0', inputs: { x: 1 }, context: {} }
const responseExample = { outputs: { value: 1.25 } }
</script>
<template>
  <div class="body flow-split">
    <aside class="flow-list">
      <div class="bar">
        <h2>
          算法版本 <b>{{ data?.items.length ?? '—' }}</b>
        </h2>
        <button aria-label="刷新算法" @click="reload" :disabled="loading"><RefreshCw /></button>
      </div>
      <label class="search"
        ><Search /><input v-model="search" placeholder="搜索算法或版本" aria-label="搜索算法"
      /></label>
      <div class="scroll">
        <button
          v-for="a in filtered"
          :key="a.id + '/' + a.version"
          class="flow-choice"
          :class="{ picked: selected === a }"
          @click="open(a)"
        >
          <div>
            <strong>{{ a.name }}</strong
            ><span class="tag">{{ displayVersion(a.version) }}</span>
          </div>
          <small
            >{{ a.id }} · {{ Object.keys(a.inputs).length }} 输入 /
            {{ Object.keys(a.outputs).length }} 输出</small
          >
        </button>
        <small v-if="search && !filtered.length">未找到匹配版本</small>
      </div>
    </aside>
    <div class="pad">
      <div class="flow-title">
        <div>
          <h1>算法管理</h1>
          <small>本机 HTTP 服务 · 允许端口 {{ data?.allowed_ports.join('、') || '未设置' }}</small>
        </div>
        <button class="btn primary" :disabled="!data?.allowed_ports.length" @click="panel = 'new'">
          <Plus />注册算法
        </button>
      </div>
      <p v-if="error" role="alert" class="flow-info flow-error">{{ error }}</p>
      <p v-else-if="data && !data.allowed_ports.length" class="flow-info">
        请先通过环境变量 TWIN_ALGORITHM_PORTS
        指定本机算法服务端口并重启工作台。普通测点和内置算子不受影响。
      </p>
      <template v-if="selected">
        <div class="card section-pad">
          <div class="flow-title">
            <div>
              <h2>
                {{ selected.name }} <span class="tag">{{ displayVersion(selected.version) }}</span>
              </h2>
              <small>{{ selected.id }} · 调用超时 {{ selected.timeout_s }} s</small>
            </div>
            <div class="flow-line">
              <button
                class="btn"
                :disabled="!data?.allowed_ports.length"
                @click="panel = 'version'"
              >
                <Plus />注册新版本
              </button>
              <button class="btn" @click="panel = 'test'"><Play />测试算法</button>
              <RouterLink
                class="btn"
                :to="{
                  name: 'pipelines',
                  query: { new: 'model', model: selected.id, version: selected.version },
                }"
              >
                <Workflow />用于新流程</RouterLink
              >
            </div>
          </div>
          <p v-if="selected.description">{{ selected.description }}</p>
          <code class="tag">{{ selected.endpoint }}</code>
        </div>
        <div class="pair split">
          <section class="card" v-for="[side, label] in sides" :key="side">
            <div class="bar">
              <h2>
                {{ label }} <b>{{ Object.keys(selected[side]).length }}</b>
              </h2>
            </div>
            <div class="scroll">
              <table class="flow-table">
                <thead>
                  <tr>
                    <th>端口</th>
                    <th>类型与单位</th>
                    <th>语义 / 维度</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="(s, name) in selected[side]" :key="name">
                    <td>
                      <code>{{ name }}</code>
                    </td>
                    <td>{{ specLabel(s) }}</td>
                    <td>
                      {{ [s.semantic, ...(s.dimensions || [])].filter(Boolean).join(' · ') || '—' }}
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </template>
      <div class="flow-empty card" v-else-if="!error">
        <Cpu />
        <h2>{{ loading ? '正在读取…' : '尚未选择算法' }}</h2>
        <p>注册外部算法的不可变版本，声明输入、输出和单位。具体测点在流程画布中绑定。</p>
      </div>
      <details class="card section-pad">
        <summary>算法服务接口约定</summary>
        <p>
          工作台向已许可的本机地址发送 POST 请求，服务按输出端口名返回结果。数组使用小端 C 顺序的
          dtype、shape 和 data_b64。
        </p>
        <pre>{{ JSON.stringify(requestExample, null, 2) }}</pre>
        <pre>{{ JSON.stringify(responseExample, null, 2) }}</pre>
      </details>
    </div>
    <AlgorithmForm
      v-if="data && (panel === 'new' || panel === 'version')"
      :previous="panel === 'version' ? selected : undefined"
      :ports="data.allowed_ports"
      @saved="saved"
      @close="panel = undefined"
    />
    <AlgorithmTest
      v-if="selected && panel === 'test'"
      :algorithm="selected"
      @close="panel = undefined"
    />
  </div>
</template>
