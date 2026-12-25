<script setup lang="ts">
import { ArrowUpRight, CircleCheck } from 'lucide-vue-next'
import ArrayPreview from '../../../shared/components/ArrayPreview.vue'
import type { TrainingExample } from '../types'

defineProps<{ example: TrainingExample }>()
</script>
<template>
  <section class="exchange card" aria-label="外部模型核对">
    <RouterLink
      class="frame"
      :to="{ name: 'experiments', query: { capture: example.capture_id } }"
      aria-label="查看留出帧和原始测量"
    >
      <ArrayPreview :resource="example.image" thumbnail="留出帧 CCD 热力图" />
    </RouterLink>
    <div class="training-copy">
      <div class="flow-line">
        <h2>光镊阵列 · 平均相对阱深估计</h2>
        <span class="matched"><CircleCheck :size="15" />留出帧推理一致</span>
      </div>
      <p>
        隔离仿真 · 外部网络用 {{ example.train_rows }} 帧训练，最后 1 帧核对接入。单帧不能评价精度。
      </p>
      <div class="flow-line links">
        <RouterLink :to="{ name: 'datasets', query: { id: example.dataset_id } }"
          >训练数据包<ArrowUpRight /></RouterLink
        >
        <RouterLink
          :to="{ name: 'algorithms', query: { id: example.model_id, version: example.version } }"
          >算法版本<ArrowUpRight /></RouterLink
        >
        <RouterLink :to="{ name: 'pipelines', query: { id: example.pipeline_id } }"
          >推理画布<ArrowUpRight /></RouterLink
        >
        <RouterLink :to="{ name: 'runs', query: { id: example.run_id } }"
          >核对运行记录<ArrowUpRight /></RouterLink
        >
      </div>
    </div>
    <div class="results">
      <dl>
        <div><dt>离线推理</dt><dd>{{ example.estimated.toFixed(6) }}</dd></div>
        <div><dt>工作台推理</dt><dd>{{ example.online_estimate.toFixed(6) }}</dd></div>
        <div><dt>仿真标签</dt><dd>{{ example.held_out_label.toFixed(6) }}</dd></div>
      </dl>
      <p>
        估计值只读。另可查看
        <RouterLink :to="{ name: 'runs', query: { pipeline: 'optical_control' } }"
          >PD 稳控建议与复测 <ArrowUpRight /></RouterLink
        >
      </p>
    </div>
  </section>
</template>
<style scoped>
.exchange {
  display: grid;
  grid-template-columns: 130px minmax(0, 1fr) minmax(310px, 32%);
  gap: 16px 22px;
  align-items: center;
  padding: 16px;
  background: linear-gradient(105deg, #f1f9f9, #fff 77%);
  border-color: #c3dddd;
}
.frame {
  overflow: hidden;
  border-radius: 7px;
  aspect-ratio: 1;
  background: #112b45;
  color: white;
}
.training-copy {
  min-width: 0;
}
.matched,
.exchange a:not(.frame) {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.matched {
  font-size: 12px;
  color: #086454;
  padding: 4px 8px;
  background: #def4ea;
  border-radius: 5px;
}
.exchange p {
  color: #486072;
  font-size: 13px;
  margin: 10px 0 13px;
  line-height: 1.65;
}
.exchange a {
  font-size: 13px;
}
.exchange a svg {
  width: 14px;
  height: 14px;
}
.exchange .links {
  gap: 6px 18px;
}
.results {
  border-left: 1px solid #d2e3e7;
  padding-left: 22px;
}
.results p {
  margin: 12px 0 0;
}
dl {
  display: flex;
  gap: 8px;
  justify-content: space-between;
  margin: 0;
}
dt {
  font-size: 12px;
  color: var(--muted);
}
dd {
  font-size: clamp(14px, 1.35vw, 20px);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  margin: 5px 0 0;
}
dl > div:nth-child(2) {
  color: var(--teal);
}
@media (max-width: 1060px) {
  .exchange {
    grid-template-columns: 125px minmax(0, 1fr);
  }
  .frame {
    grid-row: 1 / 3;
  }
  .results {
    border: none;
    padding: 0;
  }
  dl {
    max-width: 360px;
  }
}
@media (max-width: 600px) {
  .exchange {
    grid-template-columns: 78px minmax(0, 1fr);
    gap: 12px;
    padding: 12px;
  }
  .frame {
    grid-row: auto;
  }
  .training-copy {
    display: contents;
  }
  .training-copy p,
  .links,
  .results {
    grid-column: 1 / -1;
    margin: 0;
  }
  .training-copy h2 {
    font-size: 15px;
  }
  dl {
    flex-wrap: wrap;
  }
}
</style>
