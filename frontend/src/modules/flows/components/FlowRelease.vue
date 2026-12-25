<script setup lang="ts">
import { computed } from 'vue'
import { useTwin } from '../../../shared/stores/useTwin'
import { request } from '../../../shared/api/api'
import Panel from '../../../shared/components/Panel.vue'
import { key, useCommand } from '../requests'
import { triggerLabel } from '../graph'
import type { Pipeline } from '../types'

const props = defineProps<{
  command: 'publish' | 'schedule' | 'archive'
  pipe: Pipeline
  publishedName?: string
  publishedHere: boolean
}>()
const emit = defineEmits<{ close: []; updated: [flow: Pipeline]; archived: [] }>()
const twin = useTwin()
const { pending, failure, submit } = useCommand()
const labels = computed(
  () =>
    ({
      publish: ['发布流程', '确认发布'],
      schedule: props.pipe.enabled ? ['暂停调度', '确认暂停'] : ['启用调度', '确认启用'],
      archive: ['归档流程', '确认归档'],
    })[props.command],
)

function release() {
  const confirm = props.command
  submit(async () => {
    const path = 'pipelines/' + key(props.pipe.id)
    if (confirm === 'archive') {
      await request(path + '?version=' + props.pipe.version, 'DELETE')
      emit('archived')
      emit('close')
      twin.tell('流程已归档')
      return
    }
    const publish = confirm === 'publish'
    const updated = await request<Pipeline>(
      path + (publish ? '/publish' : '/enabled'),
      'POST',
      publish
        ? { version: props.pipe.version }
        : { enabled: !props.pipe.enabled, version: props.pipe.published_version },
    )
    emit('updated', updated)
    emit('close')
    twin.tell(
      publish
        ? '已发布 v' + updated.published_version
        : updated.enabled
          ? '调度已启用'
          : '调度已暂停',
    )
  })
}
</script>
<template>
  <Panel
    :title="labels[0]"
    :action="labels[1]"
    :danger="command === 'archive'"
    :busy="pending"
    :error="failure"
    @close="emit('close')"
    @submit="release"
  >
    <template v-if="command === 'publish'">
      <h2>{{ pipe.name }} · v{{ pipe.version }}</h2>
      <p>{{ pipe.nodes.length }} 个节点 · {{ triggerLabel(pipe.trigger) }}</p>
      <p class="flow-info">
        发布时将校验输入、算法与输出绑定。{{
          pipe.published_version ? '本次将替换已发布的 v' + pipe.published_version + '。' : ''
        }}发布后需单独启用调度。
      </p>
    </template>
    <template v-else-if="command === 'schedule'">
      <h2>{{ publishedName || pipe.name }} · 发布版 v{{ pipe.published_version }}</h2>
      <p v-if="pipe.published_trigger">{{ triggerLabel(pipe.published_trigger) }}</p>
      <p v-if="!publishedHere">本次只调整已发布版本的调度，当前画布的草稿不受影响。</p>
      <p class="flow-info" v-if="pipe.enabled">
        暂停后将不再自动触发。已经开始的运行请在运行记录中查看。
      </p>
      <p class="flow-info flow-warn" v-else>
        启用后会自动实时运行，按配置更新计算测点或发起仿真操作。
      </p>
    </template>
    <template v-else>
      <h2>{{ pipe.name }}</h2>
      <p class="flow-info flow-warn">
        归档后流程将从当前列表移除，无法再调度或运行。历史版本仍可从运行记录和数据集查看。
      </p>
    </template>
  </Panel>
</template>
