import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { clone } from './graph'
import type { Pipeline } from './types'

// 只撤销可编辑内容。版本、发布指针和调度状态始终来自服务端。
export function useFlowDraft(seed: Pipeline) {
  const pipe = ref(clone(seed))
  const snapshot = computed(() => {
    const { id, name, description, nodes, trigger } = pipe.value
    return JSON.stringify({ id, name, description, nodes, trigger })
  })
  const saved = ref(snapshot.value)
  const dirty = computed(() => snapshot.value !== saved.value)
  const past = ref<string[]>([])
  const future = ref<string[]>([])
  let restoring = false
  let lastInput = 0
  function separateEdit() {
    lastInput = 0
  }
  watch(snapshot, (_, old) => {
    if (restoring) return
    const time = Date.now()
    if (time - lastInput > 350 || !past.value.length) {
      past.value.push(old)
      if (past.value.length > 40) past.value.shift()
    }
    lastInput = time
    future.value = []
  })
  async function replace(value: Pipeline, reset = true) {
    restoring = true
    pipe.value = value
    if (reset) {
      saved.value = snapshot.value
      past.value = []
      future.value = []
    }
    separateEdit()
    await nextTick()
    restoring = false
  }
  async function restore(redo: boolean) {
    const previous = (redo ? future : past).value.pop()
    if (!previous) return
    const dest = redo ? past : future
    dest.value.push(snapshot.value)
    await replace({ ...pipe.value, ...JSON.parse(previous) }, false)
  }
  function mayLeave() {
    return !dirty.value || window.confirm('当前流程有未保存的修改，确定放弃并离开？')
  }
  function warn(event: BeforeUnloadEvent) {
    if (!dirty.value) return
    event.preventDefault()
    event.returnValue = ''
  }
  onBeforeRouteLeave(mayLeave)
  onBeforeRouteUpdate(mayLeave)
  onMounted(() => window.addEventListener('beforeunload', warn))
  onBeforeUnmount(() => window.removeEventListener('beforeunload', warn))
  return { pipe, snapshot, dirty, past, future, replace, restore, separateEdit }
}
