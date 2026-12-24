<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { X, ArrowRight, ArrowLeft, Check, Trash2 } from 'lucide-vue-next'
import {
  duplicate,
  fits,
  sameEdge,
  type Index,
  type Entity,
  type Edge,
  type EdgeDraft,
  type Kind,
} from '../../../shared/model.ts'
const props = defineProps<{
  index: Index
  focus: Entity
  original?: Edge
  remove: boolean
  busy: boolean
  error: string
}>()
const emit = defineEmits<{ close: []; submit: [edge: EdgeDraft] }>()
const dialog = ref<HTMLDialogElement>()
onMounted(() => dialog.value?.showModal())
const initial = props.original
const id = props.focus.node_id
const edgeId = initial?.relation_id ?? 'r_' + crypto.randomUUID()
const incoming = ref(!!initial && initial.target_id === id && initial.source_id !== id)
const peer = ref(initial ? (incoming.value ? initial.source_id : initial.target_id) : '')
function choices(kind: Kind, reverse: boolean) {
  return Array.from(props.index.nodes.values()).filter(
    (n) =>
      (kind.semantic !== 'measurement' ||
        (id !== n.node_id && Object.hasOwn(props.index.signals, reverse ? n.node_id : id))) &&
      (reverse ? fits(kind, n, props.focus) : fits(kind, props.focus, n)),
  )
}
const kinds = computed(() => [...props.index.kinds.values()])
const selected = ref(
  initial?.relation_type_id ??
    kinds.value.find((k) => choices(k, false).length || choices(k, true).length)
      ?.relation_type_id ??
    '',
)
const kind = computed(() => props.index.kinds.get(selected.value))
const outgoing = computed(() => (kind.value ? choices(kind.value, false) : []))
const inbound = computed(() => (kind.value ? choices(kind.value, true) : []))
const options = computed(() => (incoming.value ? inbound.value : outgoing.value))
function adjust() {
  if (!kind.value?.directed) incoming.value = false
  else if (!options.value.length) incoming.value = !incoming.value
  if (!options.value.some((n) => n.node_id === peer.value)) peer.value = ''
}
if (!initial) adjust()
function changeDirection(reverse: boolean) {
  incoming.value = reverse
  adjust()
}
const draft = computed<EdgeDraft>(() => ({
  relation_id: edgeId,
  relation_type_id: selected.value,
  source_id: incoming.value ? peer.value : id,
  target_id: incoming.value ? id : peer.value,
}))
const invalid = computed(() => {
  if (
    !sameEdge(
      initial,
      props.index.edges.find((e) => e.relation_id === edgeId),
    )
  )
    return '这条关系已变更，请关闭后重新打开。'
  if (props.remove) return ''
  if (!kind.value) return '请先在「关系类型」中定义适用于当前实例的关系。'
  if (!options.value.length) return '没有符合端点类型限制的实体，请更换关系类型。'
  if (!peer.value) return ''
  if (!options.value.some((n) => n.node_id === peer.value)) return '已选端点不再可用，请重新选择。'
  if (duplicate(props.index.edges, draft.value, kind.value))
    return '该关系已存在，请选择其他端点或类型。'
  return ''
})
function submit() {
  if (!invalid.value && !props.busy && peer.value)
    emit('submit', props.remove ? initial! : draft.value)
}
</script>

<template>
  <dialog ref="dialog" aria-labelledby="dialog-title" @cancel.prevent="!busy && emit('close')">
    <form @submit.prevent="submit">
      <div class="bar">
        <h2 id="dialog-title">{{ remove ? '解除关系' : initial ? '编辑关系' : '新增关系' }}</h2>
        <button type="button" :disabled="busy" aria-label="关闭" @click="emit('close')">
          <X />
        </button>
      </div>
      <section>
        <div class="hint">当前实例</div>
        <h2>{{ focus.name }}</h2>
        <template v-if="!remove">
          <label
            >关系类型
            <select v-model="selected" :disabled="busy" required @change="adjust">
              <option value="" disabled>选择关系类型</option>
              <option v-for="k in kinds" :key="k.relation_type_id" :value="k.relation_type_id">
                {{ k.name }} · {{ k.directed ? '有向' : '无向' }}
              </option>
            </select>
          </label>
          <fieldset v-if="kind?.directed" :disabled="busy">
            <legend>当前实例的方向</legend>
            <div class="directions">
              <button
                type="button"
                :aria-pressed="!incoming"
                :disabled="!outgoing.length"
                @click="changeDirection(false)"
              >
                <ArrowRight />作为起点
              </button>
              <button
                type="button"
                :aria-pressed="incoming"
                :disabled="!inbound.length"
                @click="changeDirection(true)"
              >
                <ArrowLeft />作为终点
              </button>
            </div>
          </fieldset>
          <label
            >{{ kind?.directed ? (incoming ? '起点实体' : '终点实体') : '关联实体' }}
            <select v-model="peer" :disabled="busy" required>
              <option value="" disabled>选择符合类型限制的实体</option>
              <option v-for="n in options" :key="n.node_id" :value="n.node_id">
                {{ index.label(n.node_id, true) }}{{ n.node_id === id ? '（自身）' : '' }}
              </option>
            </select>
          </label>
        </template>
        <div class="preview" v-if="peer && kind">
          <small>{{ kind.name }}</small>
          <div>
            {{ index.label(draft.source_id) }} {{ kind.directed ? '→' : '—' }}
            {{ index.label(draft.target_id) }}
          </div>
        </div>
        <p class="hint">
          {{
            remove
              ? '仅解除这条关系。两端实例、归属和历史数据均保留。'
              : '编辑关系不会改变实体树中的归属。'
          }}
        </p>
        <p role="alert" v-if="invalid || error">{{ invalid || error }}</p>
      </section>
      <footer>
        <button type="button" class="btn" :disabled="busy" @click="emit('close')">取消</button>
        <button
          class="btn primary"
          :class="{ danger: remove }"
          :disabled="busy || !!invalid || !peer"
        >
          <Trash2 v-if="remove" /><Check v-else />{{
            busy ? '提交中…' : remove ? '确认解除' : '保存关系'
          }}
        </button>
      </footer>
    </form>
  </dialog>
</template>
