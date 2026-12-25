<script setup lang="ts">
import { dtypes, type SpecFields } from '../dataSpec'
const spec = defineModel<SpecFields>({ required: true })
defineProps<{ array?: boolean }>()
</script>
<template>
  <div class="spec-editor">
    <div class="fields">
      <label
        >元素类型<select v-model="spec.dtype">
          <option v-for="dtype in dtypes" :key="dtype" :disabled="array && dtype === 'string'">
            {{ dtype }}
          </option>
        </select></label
      >
      <label>单位<input v-model="spec.unit" maxlength="64" placeholder="可留空" /></label>
    </div>
    <label
      >形状<input
        v-model="spec.shape"
        :required="array"
        :placeholder="array ? '例如 512,512' : '留空为标量，数组如 64 或 512,512'"
    /></label>
    <div class="fields">
      <label>语义<input v-model="spec.semantic" placeholder="例如 image" maxlength="64" /></label>
      <label>轴名<input v-model="spec.dimensions" placeholder="例如 row,col" /></label>
    </div>
  </div>
</template>
<style scoped>
.spec-editor {
  margin-top: 14px;
  display: grid;
  gap: 10px;
}
.spec-editor label {
  margin: 0;
}
</style>
