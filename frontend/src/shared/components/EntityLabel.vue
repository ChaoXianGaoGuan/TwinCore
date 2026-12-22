<script setup lang="ts">
import type { Index } from '../model'
defineProps<{ index: Index; id: string; compact?: boolean }>()
</script>
<template>
  <span :title="index.label(id, true)">{{ compact ? index.shortLabel(id) : index.label(id) }}</span>
</template>
