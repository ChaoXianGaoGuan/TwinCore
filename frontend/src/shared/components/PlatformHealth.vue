<script setup lang="ts">
import { computed, ref } from 'vue'
import { Activity, X } from 'lucide-vue-next'
import { useHealth } from '../stores/useHealth'
import { diskLabels, labels } from '../health'
import { dateTime } from '../format'

const props = defineProps<{ online: boolean }>()
const health = useHealth()
const status = computed(() => health.status)
const panel = ref<HTMLDialogElement>()
const stamp = (t?: number | null) => t ? dateTime(t) : '—'
const failures = computed(() => Object.values(status.value?.subscribers ?? {})
  .filter(s => s.failure_count).reduce((total, s) => total + s.failure_count, 0))
const dismissed = ref(0)
const recovered = computed(() => failures.value > dismissed.value && !health.issues.length)
const title = computed(() => !props.online || !status.value ? '状态未知'
  : health.issues.length ? '平台异常 ' + health.issues.length
  : health.waiting.length ? '等待来源报告'
  : failures.value ? '平台已恢复' : '平台正常')
function size(n?: number) {
  if (n == null) return '—'
  return n < 1024 ** 3 ? (n / 1024 ** 2).toFixed(2) + ' MiB' : (n / 1024 ** 3).toFixed(2) + ' GiB'
}
</script>

<template>
  <button class="platform" :class="{ warn: !online || health.issues.length }"
    aria-label="平台运行状态" @click="panel?.showModal()">
    <Activity :size="16" /> {{ title }}
  </button>
  <Teleport defer to="#health-messages">
    <div class="health-strip" role="alert" v-if="!online || health.issues.length">
      <span>{{ !online ? '同步中断，读数及平台状态可能已过期' : health.issues.join('　·　') }}</span>
      <button @click="panel?.showModal()">查看详情</button>
    </div>
    <div class="health-strip restored" role="status" v-else-if="recovered">
      <span>服务已恢复，本次运行有 {{ failures }} 次处理失败。历史缺口和漏报告警不会自动补录。</span>
      <button @click="panel?.showModal()">查看详情</button>
      <button @click="dismissed = failures">知道了</button>
    </div>
  </Teleport>
  <dialog ref="panel" class="platform-panel" aria-label="平台运行状态">
    <div class="bar"><h2>平台运行状态</h2><span class="spacer" />
      <button aria-label="关闭平台状态" @click="panel?.close()"><X /></button>
    </div>
    <div class="details">
      <p v-if="!online" class="warn">工作台未同步，下方为上次状态。</p>
      <template v-if="status">
        <h3>数据采集</h3>
        <p v-for="id in health.waiting" :key="id" class="warn">{{ id }} · 等待首次报告</p>
        <p v-if="!health.waiting.length && !Object.keys(status.sources).length">暂无来源报告，手工录入和流程回写无需心跳。</p>
        <section v-for="s in status.sources" :key="s.source_id">
          <div><strong>{{ s.source_id }}</strong>
            <b :class="{ warn: s.error }">{{ s.error || (s.timeout_seconds ? '正常' : '最近报告成功') }}</b>
          </div>
          最近报告 {{ stamp(s.last_report_at) }}　{{ s.timeout_seconds ? '超时 ' + s.timeout_seconds + ' 秒' : '未启用超时' }}
          <br>最近成功 {{ stamp(s.last_success_at) }}
        </section>
        <h3>数据处理</h3>
        <section v-for="(s, key) in status.subscribers" :key="key">
          <div><strong>{{ labels[key] ?? key }}</strong>
            <b :class="{ warn: s.healthy === false || s.pending?.length }">{{
              s.healthy === false ? '异常' : s.pending?.length ? '部分待验证' :
              s.healthy === null ? '等待处理' : s.failure_count ? '已恢复' : '正常'
            }}</b>
          </div>
          最近成功 {{ stamp(s.last_success) }}
          <template v-if="s.failure_count">
            <br>最近失败 {{ stamp(s.last_failure) }} · {{ s.last_error }}
            <br>累计失败 {{ s.failure_count }} 次 · 受影响样本 {{ s.failed_samples }} 条
          </template>
        </section>
        <h3>存储空间</h3>
        <section>
          <div>数据库所在分区<b>{{ diskLabels[status.storage.level] }}</b></div>
          可用 {{ size(status.storage.free_bytes) }}　数据库 {{ size(status.storage.database_bytes) }}
        </section>
        <small>计数仅覆盖本次运行。受影响样本按失败批次统计，不等于实际丢失的记录数。</small>
      </template>
    </div>
  </dialog>
</template>
<style scoped>
.platform { display:flex; align-items:center; gap:6px; color:var(--teal); white-space:nowrap }
.warn { color:#ad3d16 }
.health-strip { display:flex; align-items:center; gap:16px; background:#fff0df; color:#8d370e; padding:8px 24px; border-bottom:1px solid #eec69d }
.health-strip span { flex:1; max-height:4.6em; overflow:auto; overflow-wrap:anywhere }
.health-strip button { color:inherit; font-weight:600; white-space:nowrap }
.restored { background:#e5f5f2; color:#006b63; border-color:#b8ded8 }
.platform-panel { margin:auto; padding:0; height:fit-content; max-height:92dvh; width:min(480px,94vw); color:var(--ink); border:0; border-radius:12px; box-shadow:0 16px 54px #102f4630 }
.platform-panel::backdrop { background:#132f4455 }
.details { overflow:auto; max-height:72vh; padding:0 22px 18px; color:var(--muted); font-size:13px }
.details section { border-bottom:1px solid var(--line); padding:9px 0; overflow-wrap:anywhere }
.details section div { display:flex; justify-content:space-between; gap:12px; color:var(--ink); font-size:14px }
.details h3 { color:var(--teal); margin:18px 0 3px }
@media(max-width:850px){.platform svg{display:none}.health-strip{padding:6px 10px;gap:8px}}
</style>
