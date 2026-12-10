<script setup>
/* 手术间下拉：术间目录取自排班系统（浦江 E/Y/J/M 区、汾阳 OR、浦东、ICU/5号楼）。
 * 可直接敲字检索：「e3」「E03」「03」都能找到 E03；目录里没有的新术间也能手输（回车确认）。 */
import { computed, ref } from 'vue'
import { normalizeRoom, roomCodes, roster } from '../roster.js'

const props = defineProps({
  modelValue: { type: String, default: '' },
  size: { type: String, default: 'small' },
  invalid: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])

const query = ref('')

function hit(room, q) {
  if (!q) return true
  return room.includes(q) || room === normalizeRoom(q) || room.replace(/0(\d)$/, '$1').includes(q)
}

const groups = computed(() => {
  const q = query.value.replace(/\s+/g, '').toUpperCase()
  const out = []
  for (const s of roster.sites) {
    for (const a of s.areas) {
      const rooms = a.rooms.filter((r) => hit(r, q))
      if (rooms.length) out.push({ key: `${s.site}-${a.area}`, label: `${s.site} · ${a.area} 区（${a.rooms.length} 间）`, rooms })
    }
  }
  return out
})

/* 敲的写法归一后就是目录里的某一间（「y3」→Y03）时，不再把原文列成「新术间」选项 */
const creatable = computed(() => !roomCodes().includes(normalizeRoom(query.value)))

const value = computed({
  get: () => props.modelValue || '',
  set: (v) => emit('update:modelValue', normalizeRoom(v)),
})
</script>

<template>
  <el-select
    v-model="value" :size="size" filterable :allow-create="creatable" default-first-option clearable
    placeholder="手术间" :filter-method="(q) => (query = q)" class="room-select"
    :class="{ 'is-bad': invalid }" @visible-change="(open) => open || (query = '')"
  >
    <el-option-group v-for="g in groups" :key="g.key" :label="g.label">
      <el-option v-for="r in g.rooms" :key="r" :label="r" :value="r" />
    </el-option-group>
  </el-select>
</template>

<style scoped>
.room-select { width: 100%; }
.room-select :deep(.el-select__selected-item) { font-family: var(--font-mono, monospace); }
.is-bad :deep(.el-select__wrapper) { box-shadow: 0 0 0 1px var(--el-color-danger) inset; }
</style>
