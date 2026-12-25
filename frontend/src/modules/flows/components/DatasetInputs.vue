<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowLeft, ArrowRight, Search } from 'lucide-vue-next'
import { useTwin } from '../../../shared/stores/useTwin'
import { defaultSpec, origins, specLabel } from '../../../shared/dataSpec'
import { dateTime } from '../../../shared/format'
import { portKey, type DatasetChoice } from '../graph'
import type { Capture, Options } from '../types'

const props = defineProps<{ capture?: Capture; ids: string[]; range?: Options }>()
const emit = defineEmits<{ choose: [columns: DatasetChoice[]] }>()
const twin = useTwin()
const sameCapture = ref(!!props.capture)
const ids = props.ids.length ? props.ids : Object.keys(twin.data!.signals)
const search = ref(''),
  limit = ref(80),
  error = ref('')
let numeric = 0,
  image = false
const rows = ref(
  ids.flatMap((id, index) => {
    const s = twin.data!.signals[id]
    if (!s || s.value_type === 'waveform') return []
    const info = props.capture?.signals[id]
    const truth = info?.origin === 'truth' || s.origin === 'truth'
    const origin = truth ? 'truth' : info?.origin || s.origin
    const title = info?.name || twin.index!.shortLabel(id) || id
    const spec = info?.data_spec || defaultSpec(s)
    const role: DatasetChoice['role'] = truth ? 'label' : 'feature'
    const pickImage = !!props.capture && !truth && spec.semantic === 'image' && !image
    if (pickImage) image = true
    const checked =
      !truth &&
      (props.capture
        ? pickImage || (s.value_type === 'number' && numeric++ < 3)
        : !!props.ids.length)
    return [
      {
        id,
        truth,
        role,
        checked,
        title,
        spec,
        origin,
        source: s.source_id,
        column: portKey.test(id) && id !== 'timestamp' ? id : 'value_' + (index + 1),
      },
    ]
  }),
)
const filtered = computed(() =>
  rows.value.filter((row) =>
    [row.title, row.id, row.source, row.spec.unit]
      .join(' ')
      .toLowerCase()
      .includes(search.value.trim().toLowerCase()),
  ),
)
const picked = computed(() => rows.value.filter((row) => row.checked))
const labels = computed(() => picked.value.filter((row) => row.role === 'label').length)
function chooseAll() {
  let count = picked.value.length
  for (const row of filtered.value) {
    if (count >= 255) break
    if (!row.truth && !row.checked && row.role === 'feature') {
      row.checked = true
      count++
    }
  }
}
function next() {
  error.value = ''
  const used = new Set<string>(['timestamp'])
  const result: DatasetChoice[] = []
  for (const row of picked.value) {
    const name = row.column.trim()
    if (!portKey.test(name) || used.has(name)) {
      error.value =
        '请检查“' +
        row.title +
        '”的列名。使用英文字母开头，限字母、数字、下划线、短横线，不能重复或使用 timestamp。'
      return
    }
    used.add(name)
    result.push({
      id: row.id,
      column: name,
      role: row.role,
      name: row.title.slice(0, 120),
      sameCapture: sameCapture.value,
    })
  }
  emit('choose', result)
}
</script>
<template>
  <div class="pad data-builder">
    <div class="flow-title">
      <div>
        <RouterLink
          :to="
            capture
              ? {
                  name: 'experiments',
                  query: { session: capture.session_id, capture: capture.capture_id },
                }
              : { name: 'pipelines' }
          "
        >
          <ArrowLeft />{{ capture ? '返回实验归档' : '返回流程列表' }}
        </RouterLink>
        <h1>选择训练数据列</h1>
        <small v-if="capture"
          >{{ capture.source_id }} · {{ capture.kind }} · {{ dateTime(capture.ended_at) }} ·
          同类型批次</small
        >
        <small v-else-if="range?.start != null && range.end != null"
          >{{ dateTime(range.start) }} 至 {{ dateTime(range.end) }}</small
        >
      </div>
      <div class="flow-line">
        <button class="btn" @click="emit('choose', [])">空白数据集</button>
        <button class="btn primary" :disabled="!picked.length || picked.length > 255" @click="next">
          进入画布 <ArrowRight />
        </button>
      </div>
    </div>
    <div class="flow-info">
      每个测点对应一列，可在画布继续添加单位换算、筛选和窗口。时间列自动生成，仿真真值仅可作为训练标签。
      <label v-if="capture">
        <input type="checkbox" v-model="sameCapture" />
        要求同批采集 · 每行按批次 ID 核对所选测点，取消后允许按时间跨批次对齐。
      </label>
    </div>
    <section class="card">
      <div class="bar">
        <label class="search"
          ><Search /><input
            v-model="search"
            placeholder="搜索测点、单位或来源"
            aria-label="搜索候选列"
            @input="limit = 80"
        /></label>
        <button class="text" :disabled="picked.length >= 255" @click="chooseAll">
          勾选匹配特征
        </button>
        <button class="text" @click="rows.forEach((row) => (row.checked = false))">清空</button>
        <span class="spacer" />
        <span class="tag" data-tone="ok">{{ picked.length - labels }} 项特征</span>
        <span class="tag" data-tone="warn">{{ labels }} 个标签</span>
        <small>最多 255 列</small>
      </div>
      <p v-if="error" class="flow-info flow-error" role="alert">{{ error }}</p>
      <div class="scroll">
        <table class="flow-table">
          <thead>
            <tr>
              <th>测点</th>
              <th>数据规格</th>
              <th>产生方式</th>
              <th>训练用途</th>
              <th>CSV 列名</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row of filtered.slice(0, limit)"
              :key="row.id"
              :class="{ chosen: row.checked }"
            >
              <td>
                <label
                  ><input
                    type="checkbox"
                    v-model="row.checked"
                    :aria-label="'选择 ' + row.title"
                    :disabled="!row.checked && picked.length >= 255"
                  />
                  <span
                    >{{ row.title }}<small>{{ row.source }} · {{ row.id }}</small></span
                  >
                </label>
              </td>
              <td>
                <code>{{ specLabel(row.spec) }}</code>
              </td>
              <td>
                <span :class="{ truth: row.truth }">{{
                  row.origin ? origins[row.origin] : row.source
                }}</span>
              </td>
              <td>
                <select
                  class="flow-field"
                  v-model="row.role"
                  :disabled="row.truth || !row.checked"
                  :aria-label="row.title + ' 训练用途'"
                >
                  <option value="feature" :disabled="row.truth">输入特征</option>
                  <option value="label">训练标签</option>
                </select>
              </td>
              <td>
                <input
                  class="flow-field"
                  v-model="row.column"
                  :disabled="!row.checked"
                  :aria-label="row.title + ' 列名'"
                  maxlength="64"
                />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="section-pad" v-if="!filtered.length">
        没有匹配测点。可返回模型工作台添加时序实例。
      </div>
      <div class="section-pad" v-if="filtered.length > limit">
        <button class="text" @click="limit += 80">加载更多 · 共 {{ filtered.length }} 项</button>
      </div>
    </section>
  </div>
</template>
<style scoped>
.data-builder {
  padding: 21px clamp(12px, 3vw, 44px);
}
.data-builder .flow-title a {
  font-size: 13px;
  margin-bottom: 7px;
}
.bar .search {
  margin: 0;
}
.data-builder label {
  display: flex;
  gap: 9px;
  align-items: center;
  cursor: pointer;
}
.data-builder label small {
  display: block;
  font-size: 12px;
}
.data-builder input[type='checkbox'] {
  width: 16px;
  height: 16px;
  flex: none;
  accent-color: var(--teal);
}
.data-builder .flow-field {
  min-width: 110px;
  width: 100%;
  max-width: 250px;
}
.data-builder .flow-field:disabled {
  background: var(--faint);
  color: var(--muted);
}
.data-builder td:first-child {
  min-width: 210px;
}
.truth {
  color: var(--amber);
}
@media (max-width: 700px) {
  .data-builder .scroll table,
  .data-builder tbody {
    display: block;
  }
  .data-builder thead {
    display: none;
  }
  .data-builder .scroll tr {
    display: grid;
    grid-template-columns: 1fr 1fr;
    padding: 9px 10px;
    border-top: 1px solid var(--line);
    gap: 4px 8px;
  }
  .data-builder .scroll td {
    padding: 2px;
    min-width: 0;
    border: none;
  }
  .data-builder .scroll td:first-child {
    grid-column: 1 / -1;
  }
}
</style>
