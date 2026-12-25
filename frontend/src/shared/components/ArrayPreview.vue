<script setup lang="ts">
import { computed, ref, shallowRef, watch, watchEffect } from 'vue'
import { Download } from 'lucide-vue-next'
import { bytesLabel, decodeResource, planeSize, resourcePath, valueUnit } from '../dataSpec'
import type { ArrayResource, DataSpec } from '../model'
import { formatNumber } from '../format'

const props = defineProps<{ resource: ArrayResource; spec?: DataSpec | null; thumbnail?: string }>()
const read = shallowRef<ReturnType<typeof decodeResource>>()
const error = ref('')
const canvas = ref<HTMLCanvasElement>()
const slice = ref(0),
  x = ref(0),
  y = ref(0),
  fold = ref(false)
const square = computed(
  () => props.resource.shape.length === 1 && Number.isInteger(Math.sqrt(props.resource.shape[0])),
)
const size = computed(() => planeSize(props.resource.shape, fold.value))
const href = computed(() => resourcePath(props.resource.resource_id))
const offset = computed(() => slice.value * size.value.width * size.value.height)
const current = computed(() => read.value?.(offset.value + y.value * size.value.width + x.value))
const numeric = ref(false)
const ratio = computed(() => Math.min(9, Math.max(0.65, size.value.width / size.value.height)))
const visible = (index: number, length: number) => {
  const first = Math.floor(index / 8) * 8
  return Array.from({ length: Math.min(8, length - first) }, (_, i) => first + i)
}
const rows = computed(() => visible(y.value, size.value.height))
const columns = computed(() => visible(x.value, size.value.width))
function exact(row: number, col: number) {
  return read.value?.(offset.value + row * size.value.width + col)
}
const range = ref<{ min: number; max: number }>()
const axes = computed(() => props.spec?.dimensions?.join(' × '))
function pick(event: MouseEvent) {
  const c = canvas.value
  if (!c) return
  const box = c.getBoundingClientRect()
  x.value = Math.min(
    size.value.width - 1,
    Math.max(0, Math.floor(((event.clientX - box.left) / box.width) * size.value.width)),
  )
  y.value = Math.min(
    size.value.height - 1,
    Math.max(0, Math.floor(((event.clientY - box.top) / box.height) * size.value.height)),
  )
}
watch(
  () => props.resource,
  async (resource, _, cleanup) => {
    read.value = undefined
    error.value = ''
    range.value = undefined
    x.value = y.value = slice.value = 0
    fold.value = false
    numeric.value = false
    const abort = new AbortController()
    cleanup(() => abort.abort())
    try {
      if (resource.nbytes > 32 * 1024 ** 2) throw Error('超过 32 MiB，请下载原始文件查看')
      const reply = await fetch(href.value, {
        signal: AbortSignal.any([abort.signal, AbortSignal.timeout(15000)]),
      })
      if (!reply.ok) throw Error('读取数组失败，请检查数据资源是否可用')
      const data = await reply.arrayBuffer()
      if (!abort.signal.aborted) read.value = decodeResource(resource, data)
    } catch (e) {
      if (!abort.signal.aborted) error.value = (e as Error).message
    }
  },
  { immediate: true },
)
watch(fold, () => {
  x.value = y.value = 0
})

// 只渲染最后两维的当前切片，限制位图边长，查看坐标始终对应原数据。
watchEffect(() => {
  const c = canvas.value,
    get = read.value
  if (!c || !get) return
  const { width, height } = size.value
  c.width = Math.min(width, 1024)
  c.height = Math.min(height, 1024)
  const ctx = c.getContext('2d')
  if (!ctx) return
  const pixels = ctx.createImageData(c.width, c.height)
  const buffer = new Float64Array(c.width * c.height)
  let min = Infinity,
    max = -Infinity
  for (let row = 0; row < c.height; row++) {
    const at = offset.value + Math.floor((row * height) / c.height) * width
    for (let col = 0; col < c.width; col++) {
      const n = get(at + Math.floor((col * width) / c.width))
      buffer[row * c.width + col] = n
      if (Number.isFinite(n)) {
        min = Math.min(min, n)
        max = Math.max(max, n)
      }
    }
  }
  range.value = Number.isFinite(min) ? { min, max } : undefined
  for (let i = 0; i < buffer.length; i++) {
    const p = pixels.data
    if (!Number.isFinite(buffer[i])) continue
    const t = max === min ? 0.5 : (buffer[i] - min) / (max - min)
    p[4 * i] = 13 + 22 * t + 200 * Math.pow(t, 3)
    p[4 * i + 1] = 34 + 208 * Math.sqrt(t)
    p[4 * i + 2] = 62 + 109 * Math.sin(t * Math.PI) + 72 * t
    p[4 * i + 3] = 255
  }
  ctx.putImageData(pixels, 0, 0)
})
function selectCell(col: number, row: number) {
  x.value = col
  y.value = row
}
</script>
<template>
  <template v-if="thumbnail">
    <small v-if="error" role="alert">{{ error }}</small>
    <canvas v-else class="thumbnail" ref="canvas" role="img" :aria-label="thumbnail" />
  </template>
  <div v-else class="array-preview">
    <div class="meta">
      <span
        >{{ resource.dtype }} [{{ resource.shape.join(' × ') }}] ·
        {{ bytesLabel(resource.nbytes) }}</span
      >
      <a :href="href" :download="resource.resource_id + '.bin'"><Download />下载原始字节</a>
    </div>
    <small v-if="axes">{{ axes }}</small>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!read" role="status">正在读取…</p>
    <template v-else>
      <label v-if="size.slices > 1"
        >切片 {{ slice + 1 }} / {{ size.slices }}
        <input v-model.number="slice" type="range" :max="size.slices - 1" min="0" />
      </label>
      <label v-if="square"
        ><input v-model="fold" type="checkbox" /> 按
        {{ Math.sqrt(resource.shape[0]) }} 列逐行排布</label
      >
      <div class="meta">
        <button type="button" class="text" @click="numeric = !numeric">
          {{ numeric ? '查看热力图' : '查看数值表' }}
        </button>
        <small v-if="numeric">按原始索引分块，每块最多 8 × 8。</small>
        <small v-else>当前切片自动色阶</small>
      </div>
      <div v-if="numeric" class="numbers">
        <table>
          <thead>
            <tr>
              <th>行 / 列</th>
              <th v-for="col in columns" :key="col">{{ col }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row">
              <th>{{ row }}</th>
              <td v-for="col in columns" :key="col">
                <button
                  type="button"
                  :class="{ picked: x === col && y === row }"
                  :title="String(exact(row, col))"
                  @click="selectCell(col, row)"
                >
                  {{ formatNumber(exact(row, col)!) }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <canvas
        v-else
        ref="canvas"
        role="img"
        :aria-label="resource.shape.join(' × ') + ' 数组预览'"
        @pointermove="pick"
        @click="pick"
        :style="{
          aspectRatio: String(ratio),
          maxWidth: 'min(100%, ' + Math.min(400, ratio * 360) + 'px)',
        }"
      />
      <div v-if="range && !numeric" class="scale">
        {{ formatNumber(range.min) }}
        <div></div>
        {{ formatNumber(range.max) }}
      </div>
      <small v-if="!numeric && (size.width > 1024 || size.height > 1024)"
        >预览已抽样，色阶只覆盖预览值。</small
      >
      <label v-if="size.height > 1"
        >行 {{ y }}<input type="range" v-model.number="y" min="0" :max="size.height - 1"
      /></label>
      <label
        >{{ size.height > 1 ? '列' : '索引' }} {{ x
        }}<input type="range" v-model.number="x" min="0" :max="size.width - 1"
      /></label>
      <p>
        索引 {{ offset + y * size.width + x }} · <b>{{ current }}</b> {{ valueUnit(spec?.unit) }}
      </p>
    </template>
  </div>
</template>
<style scoped>
.array-preview {
  display: grid;
  gap: 8px;
  width: 100%;
  min-width: 0;
  font-size: 13px;
  font-weight: 400;
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
.meta,
label,
.scale {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.meta {
  justify-content: space-between;
}
canvas {
  display: block;
  justify-self: center;
  max-height: 360px;
  max-width: 100%;
  width: auto;
  height: auto;
  image-rendering: pixelated;
  cursor: crosshair;
  object-fit: fill;
}
canvas[style] {
  width: 100%;
  max-width: 400px;
}
canvas.thumbnail {
  width: 100%;
  cursor: inherit;
  image-rendering: auto;
}
.numbers {
  max-width: 100%;
  min-width: 0;
  overflow: auto;
}
.numbers table {
  table-layout: auto;
  width: 100%;
  font-size: 12px;
}
.numbers th,
.numbers td {
  padding: 2px;
  white-space: nowrap;
  text-align: center;
}
.numbers button {
  padding: 4px 6px;
  width: 100%;
}
.numbers button.picked {
  background: var(--teal);
  color: white;
  border-radius: 4px;
}
input[type='range'] {
  flex: 1;
  min-width: 0;
  accent-color: var(--teal);
}
.scale {
  color: var(--muted);
  font-size: 12px;
}
.scale div {
  height: 7px;
  flex: 1;
  background: linear-gradient(to right, #0d223e, #166fa4, #3198d0, #91dcbc, #ebf286);
}
</style>
