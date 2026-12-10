<script setup>
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, Close, Plus } from '@element-plus/icons-vue'
import { api } from '../api.js'
import { matchingSections, operatorLabels, operatorsFor, searchFilters } from '../searchConditions.js'

const props = defineProps({
  filters: { type: Array, required: true },
  initiallyOpen: Boolean,
})
const emit = defineEmits(['apply'])
const expanded = ref(Boolean(props.initiallyOpen))
const sections = ref([])
const loading = ref(false)
const loadError = ref('')
const showValidation = ref(false)
let nextId = 0
function newRow() {
  return { id: ++nextId, field: '', keyword: '', op: '', value: null, min: null, max: null }
}
const rows = ref(props.filters.length ? props.filters.map(filter => ({
  ...newRow(), field: filter.field, op: filter.op,
  value: filter.op === 'range' ? null : Array.isArray(filter.value) ? [...filter.value] : filter.value,
  min: filter.value?.min ?? null, max: filter.value?.max ?? null,
})) : [newRow()])
const fields = computed(() => new Map(sections.value.flatMap(section =>
  section.fields.map(field => [field.key, field]))))
const draft = computed(() => {
  if (!sections.value.length) return { filters: props.filters }
  try {
    return { filters: searchFilters(rows.value, fields.value) }
  } catch (error) {
    return { error: error.message }
  }
})
const dirty = computed(() => Boolean(draft.value.error)
  || JSON.stringify(draft.value.filters) !== JSON.stringify(props.filters))

async function loadCatalog() {
  if (loading.value || sections.value.length) return
  loading.value = true
  loadError.value = ''
  try {
    sections.value = (await api.get('/cases/search-fields')).sections
  } catch (error) {
    loadError.value = error.message
  } finally {
    loading.value = false
  }
}
function toggle() {
  expanded.value = !expanded.value
  if (expanded.value) loadCatalog()
}
onMounted(() => { if (expanded.value) loadCatalog() })
function selectField(row, key) {
  const field = fields.value.get(key)
  Object.assign(row, {
    field: key, keyword: '', op: operatorsFor(field)[0],
    value: field.type === 'multi' ? [] : null, min: null, max: null,
  })
}
function removeRow(index) {
  rows.value.splice(index, 1)
  if (!rows.value.length) rows.value.push(newRow())
}
function reset() {
  rows.value = [newRow()]
  showValidation.value = false
}
function clear() {
  reset()
  emit('apply', [])
}
function apply() {
  showValidation.value = true
  if (!draft.value.error) emit('apply', draft.value.filters)
}
function searchFromMain() {
  if (expanded.value) apply()
  else emit('apply', props.filters)
}
defineExpose({ reset, expanded, searchFromMain })
</script>

<template>
  <section class="advanced">
    <button type="button" class="toggle" :aria-expanded="expanded" aria-controls="advanced-fields"
            @click="toggle">
      <el-icon class="chevron" :class="{ expanded }"><ArrowRight /></el-icon>
      <span>复杂检索</span>
      <span v-if="filters.length" class="count">已应用 {{ filters.length }} 条</span>
      <span v-if="dirty" class="pending">有待应用的修改</span>
    </button>
    <div v-show="expanded" id="advanced-fields" class="panel">
      <div v-if="loading" role="status" class="note">正在加载表单栏目…</div>
      <div v-else-if="loadError" role="alert" class="error">
        无法加载表单栏目。{{ loadError }}
        <el-button size="small" @click="loadCatalog">重试</el-button>
      </div>
      <template v-else-if="sections.length">
        <p class="note">同时满足以下条件和上方快捷筛选的病例才会显示。</p>
        <div v-for="(row, index) in rows" :key="row.id" class="condition">
          <el-select :model-value="row.field || undefined" filterable :aria-label="`第 ${index + 1} 条检索栏目`"
                     placeholder="选择或搜索表单栏目" no-match-text="没有匹配的栏目"
                     :filter-method="text => row.keyword = text" @visible-change="row.keyword = ''"
                     @update:model-value="key => selectField(row, key)">
            <el-option-group v-for="section in matchingSections(sections, row.keyword)"
                             :key="section.id" :label="section.title">
              <el-option v-for="field in section.fields" :key="field.key" :label="field.label" :value="field.key" />
            </el-option-group>
          </el-select>
          <template v-if="row.field">
            <el-select v-model="row.op" :aria-label="`${fields.get(row.field).label}匹配方式`">
              <el-option v-for="op in operatorsFor(fields.get(row.field))" :key="op" :label="operatorLabels[op]" :value="op" />
            </el-select>
            <div class="operand">
              <el-input v-if="row.op === 'contains'" v-model="row.value" placeholder="输入关键词" clearable
                        :aria-label="fields.get(row.field).label" @keyup.enter="apply" />
              <div v-else-if="row.op === 'range'" class="bounds">
                <template v-if="fields.get(row.field).type === 'date'">
                  <el-date-picker v-model="row.min" type="date" value-format="YYYY-MM-DD" placeholder="起始日期" aria-label="起始日期" />
                  <span>至</span>
                  <el-date-picker v-model="row.max" type="date" value-format="YYYY-MM-DD" placeholder="截止日期" aria-label="截止日期" />
                </template>
                <template v-else>
                  <el-input-number v-model="row.min" :controls="false" placeholder="最小值" aria-label="最小值" @keyup.enter="apply" />
                  <span>至</span>
                  <el-input-number v-model="row.max" :controls="false" placeholder="最大值" aria-label="最大值" @keyup.enter="apply" />
                  <span v-if="fields.get(row.field).unit">{{ fields.get(row.field).unit }}</span>
                </template>
              </div>
              <el-select v-else-if="row.op === 'eq' || row.op === 'all' || row.op === 'any'"
                         v-model="row.value" :multiple="fields.get(row.field).type === 'multi'"
                         :key="row.field" filterable clearable :aria-label="fields.get(row.field).label"
                         :placeholder="fields.get(row.field).type === 'multi' ? '选择一项或多项' : '请选择'">
                <el-option v-for="opt in fields.get(row.field).options" :key="String(opt.value)"
                           :label="opt.label" :value="opt.value" />
              </el-select>
            </div>
          </template>
          <el-button v-if="row.field || rows.length > 1" class="remove" :icon="Close" text
                     :aria-label="`移除第 ${index + 1} 条条件`" title="移除条件" @click="removeRow(index)" />
        </div>
        <p v-if="showValidation && draft.error" class="error" role="alert">{{ draft.error }}</p>
        <div class="actions">
          <el-button :icon="Plus" @click="rows.push(newRow())">添加条件</el-button>
          <div class="apply-actions">
            <el-button v-if="filters.length || rows.some(row => row.field)" text @click="clear">清空复杂条件</el-button>
            <el-button type="primary" @click="apply">应用条件</el-button>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.advanced { margin-top: 16px; border-top: 1px solid var(--hairline); }
.toggle { border: 0; background: none; padding: 14px 2px 0; display: flex; align-items: center;
  gap: 8px; color: var(--ink); cursor: pointer; font: inherit; font-size: 14px; font-weight: 600; }
.toggle:hover { color: var(--primary); }
.chevron { transition: transform .15s; }
.chevron.expanded { transform: rotate(90deg); }
.count { color: var(--primary); }
.count, .pending { font-weight: 400; font-size: 12px; }
.pending, .note { color: var(--graphite); }
.note { margin: 8px 0 12px; font-size: 13px; }
.panel { padding-top: 4px; }
.condition { display: grid; grid-template-columns: minmax(150px, 1.1fr) minmax(145px, .65fr) minmax(200px, 1.6fr) 34px;
  gap: 8px; align-items: start; margin-bottom: 8px; }
.condition > *, .operand, .bounds > * { min-width: 0; }
.remove { grid-column: 4; padding: 8px; }
.bounds, .actions, .apply-actions { display: flex; align-items: center; gap: 8px; }
.bounds > span { color: var(--graphite); font-size: 13px; }
.bounds :deep(.el-input-number), .bounds :deep(.el-date-editor.el-input) { width: 100%; flex: 1; }
.actions { flex-wrap: wrap; justify-content: space-between; padding-top: 4px; }
.actions :deep(.el-button + .el-button) { margin-left: 0; }
.error { font-size: 13px; color: var(--late-text); }
@media (max-width: 1050px) {
  .condition { grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr) 34px; }
  .operand { grid-column: 1 / 3; }
  .operand:empty { display: none; }
  .remove { grid-column: 3; grid-row: 1; }
}
@media (max-width: 520px) {
  .condition { grid-template-columns: minmax(0, 1fr) 32px; }
  .condition > .el-select, .operand { grid-column: 1; }
  .remove { grid-column: 2; }
}
</style>
