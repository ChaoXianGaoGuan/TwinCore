<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { X } from 'lucide-vue-next'
defineProps<{
  title: string
  action: string
  error?: string
  busy?: boolean
  danger?: boolean
  disabled?: boolean
}>()
defineEmits<{ close: []; submit: [] }>()
const panel = ref<HTMLDialogElement>()
onMounted(() => panel.value?.showModal())
</script>
<template>
  <dialog ref="panel" class="manager" :aria-label="title" @cancel.prevent="!busy && $emit('close')">
    <form @submit.prevent="!busy && !disabled && $emit('submit')">
      <div class="bar">
        <h2>{{ title }}</h2>
        <button type="button" aria-label="关闭" :disabled="busy" @click="$emit('close')"><X /></button>
      </div>
      <section><slot /></section>
      <div v-if="error" role="alert" class="message">{{ error }}</div>
      <footer>
        <slot name="actions" /><button
          type="button"
          class="btn"
          :disabled="busy"
          @click="$emit('close')"
        >
          取消
        </button>
        <button type="submit" class="btn primary" :class="{ danger }" :disabled="disabled || busy">
          {{ busy ? '处理中…' : action }}
        </button>
      </footer>
    </form>
  </dialog>
</template>
