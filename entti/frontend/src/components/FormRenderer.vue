<script setup>
/* JSON 定义驱动的表单。
 *
 * 级联规则全部来自 form_v9.16.json，这里不硬编码任何一条临床逻辑：
 *   条件组：gate 选「有」→ 展开勾选项 → 勾中带程度的项 → 再展开程度单选
 *
 * 控件用 Element Plus，但选项的轻/中/重着色是自定义的——这是本系统特有的
 * 临床语义，让填表人当场看到自己勾的这一项有多重，Element Plus 没有对应物。
 */
import { computed } from 'vue'

const props = defineProps({
  schema: { type: Object, required: true },
  modelValue: { type: Object, required: true },
  errors: { type: Array, default: () => [] },
  scores: { type: Object, default: () => ({}) },
  readonly: { type: Boolean, default: false },
  touchFriendly: { type: Boolean, default: false },
  collapsed: { type: Object, default: () => ({}) },
  locked: { type: Array, default: () => [] }, // 单独锁住的字段，如视频归档后的拼音与住院号
})
const emit = defineEmits(['update:modelValue', 'toggle-section'])

const errorFor = computed(() => {
  const m = {}
  for (const e of props.errors) m[e.field] = e.message
  return m
})

function set(key, value) {
  emit('update:modelValue', { ...props.modelValue, [key]: value })
}
const val = (key) => props.modelValue[key]

/* —— 条件组 —— */

const picked = (group) => {
  const v = props.modelValue[group.key]
  return Array.isArray(v) ? v : []
}
const isOn = (group, itemKey) => picked(group).includes(itemKey)

function setItems(group, next) {
  const before = picked(group)
  const patch = { ...props.modelValue, [group.key]: next }
  // 取消勾选时把它的程度一并清掉，免得残留值继续参与评分
  for (const it of group.items) {
    if (it.grades && before.includes(it.key) && !next.includes(it.key)) {
      patch[it.grades.key] = null
    }
  }
  emit('update:modelValue', patch)
}

function setGate(group, value) {
  const patch = { ...props.modelValue, [group.gate.key]: value }
  if (value === false) {
    patch[group.key] = [] // 选「无」就清空整组，避免 gate 与勾选项打架
    for (const it of group.items) if (it.grades) patch[it.grades.key] = null
  } else if (!Array.isArray(patch[group.key])) {
    patch[group.key] = []
  }
  emit('update:modelValue', patch)
}

const gradedOn = (group) => group.items.filter((i) => i.grades && isOn(group, i.key))
const savedLegacyGrade = (grades) => grades.options.find((option) => option.legacy && option.value === val(grades.key))

/* —— TVE 病变矩阵 —— */

const sideOn = (rowKey, side) => ((props.modelValue.tve_lesions || {})[rowKey] || []).includes(side)

function setSides(rowKey, sides) {
  const l = { ...(props.modelValue.tve_lesions || {}) }
  if (sides.length) l[rowKey] = sides
  else delete l[rowKey]
  set('tve_lesions', l)
}

const sidesOf = (rowKey) => (props.modelValue.tve_lesions || {})[rowKey] || []

/* —— 自动计算字段的展示 —— */

function calc(field) {
  const s = props.scores || {}
  if (field.compute === 'bmi') return { text: s.bmi == null ? '—' : String(s.bmi) }
  if (field.compute === 'suggested_grade') {
    const g = s.suggested_grade
    if (!g) return { text: '—' }
    if (g.status === 'pending') return { text: '待评估', note: g.reason, kind: 'muted' }
    return {
      text: g.grade,
      note: g.reason,
      kind: g.grade.startsWith('1') ? 'ok' : g.grade.startsWith('2') ? 'warn' : 'late',
    }
  }
  const r = s[field.compute]
  if (!r) return { text: '—' }
  if (r.status === 'not_assessed') return { text: '未评估', note: '该组未填写', kind: 'muted' }
  if (r.status === 'incomplete') return { text: '未完成', note: `还差 ${r.missing.length} 项`, kind: 'muted' }
  if (r.status === 'abandoned') return { text: '∞', note: '放弃插管', kind: 'late' }
  const kind =
    ['高风险', '风险最高', '中重度困难'].includes(r.band) ? 'late'
      : ['中风险', '风险升高', '轻度困难'].includes(r.band) ? 'warn' : 'ok'
  return { text: `${r.score}${r.max ? ' / ' + r.max : ''}`, note: r.band, kind,
           detail: r.detail, missing: r.missing }
}

const visible = (sec) => !props.collapsed[sec.id]
</script>

<template>
  <div class="form">
    <el-card v-for="sec in schema.sections" :key="sec.id" shadow="never" class="fsec">
      <template #header>
        <div class="fsec-head" :class="{ clickable: sec.collapsible }"
             @click="sec.collapsible && emit('toggle-section', sec.id)">
          <span>{{ sec.title }}</span>
          <el-link v-if="sec.collapsible" type="primary" :underline="false">
            {{ visible(sec) ? '收起' : '展开' }}
          </el-link>
        </div>
      </template>

      <el-alert v-if="sec.note && visible(sec)" :title="sec.note" type="info"
                :closable="false" class="fsec-note" />

      <div v-if="visible(sec)" class="fields">
        <template v-for="f in sec.fields" :key="f.key">
          <!-- 条件组 -->
          <div v-if="f.type === 'checkbox_group'" class="group">
            <el-form-item :label="f.gate.label" :error="errorFor[f.gate.key]">
              <el-radio-group :model-value="val(f.gate.key)" :disabled="readonly"
                              @update:model-value="setGate(f, $event)">
                <el-radio-button v-for="o in f.gate.options" :key="String(o.value)" :value="o.value">
                  {{ o.label }}
                </el-radio-button>
              </el-radio-group>
            </el-form-item>

            <div v-if="val(f.gate.key) === true" class="group-body">
              <el-form-item :error="errorFor[f.key]">
                <el-checkbox-group v-if="!f.single" :model-value="picked(f)" :disabled="readonly"
                                   class="sev-group" @update:model-value="setItems(f, $event)">
                  <el-checkbox v-for="it in f.items" :key="it.key" :value="it.key" border
                               :class="`sev-${it.severity || 'graded'}`" :title="it.hint || ''">
                    {{ it.label }}
                  </el-checkbox>
                </el-checkbox-group>
                <el-radio-group v-else :model-value="picked(f)[0] ?? null" :disabled="readonly"
                                class="sev-group" @update:model-value="setItems(f, [$event])">
                  <el-radio v-for="it in f.items" :key="it.key" :value="it.key" border
                            :class="`sev-${it.severity || 'graded'}`">
                    {{ it.label }}
                  </el-radio>
                </el-radio-group>
              </el-form-item>

              <!-- 勾中带程度的项后弹出的分级 -->
              <div v-for="it in gradedOn(f)" :key="it.key + '-g'" class="grade">
                <p v-if="savedLegacyGrade(it.grades)" class="legacy-grade">
                  {{ it.label }}原记录：{{ savedLegacyGrade(it.grades).label }}
                </p>
                <el-form-item :label="`${it.label} · ${it.grades.label}`"
                              :error="errorFor[it.grades.key]">
                  <el-radio-group :model-value="val(it.grades.key)" :disabled="readonly"
                                  class="sev-group" @update:model-value="set(it.grades.key, $event)">
                    <el-radio v-for="o in it.grades.options.filter(option => !option.legacy)" :key="o.value" :value="o.value" border
                              :class="`sev-${o.severity}`">
                      {{ o.label }}
                    </el-radio>
                  </el-radio-group>
                </el-form-item>
              </div>
            </div>
          </div>

          <!-- TVE 左右矩阵 -->
          <el-form-item v-else-if="f.type === 'side_matrix'" :label="f.label">
            <div class="matrix">
              <div v-for="row in f.rows" :key="row.key" class="mrow">
                <span class="mname">{{ row.label }}</span>
                <el-tag size="small" type="info" effect="plain" class="mono">{{ row.points }} 分</el-tag>
                <el-checkbox-group :model-value="sidesOf(row.key)" :disabled="readonly" size="small"
                                   @update:model-value="setSides(row.key, $event)">
                  <el-checkbox-button v-for="s in f.sides" :key="s.value" :value="s.value">
                    {{ s.label }}
                  </el-checkbox-button>
                </el-checkbox-group>
              </div>
            </div>
            <div class="hint">左右侧仅作记录，计分按位置只计一次</div>
          </el-form-item>

          <!-- 自动计算 -->
          <div v-else-if="f.type === 'computed'" class="calc">
            <div class="calc-label">
              {{ f.label }}
              <el-tag v-if="f.badge" type="warning" size="small" effect="light">{{ f.badge }}</el-tag>
            </div>
            <div class="calc-body">
              <b :class="calc(f).kind">{{ calc(f).text }}</b>
              <span v-if="calc(f).note" class="calc-note">{{ calc(f).note }}</span>
            </div>
            <el-collapse v-if="calc(f).detail && calc(f).detail.length" class="calc-detail">
              <el-collapse-item title="得分来源" :name="f.key">
                <div v-for="(d, i) in calc(f).detail" :key="i" class="dline">
                  <span>{{ d.item }}</span><b class="mono">+{{ d.points }}</b>
                </div>
              </el-collapse-item>
            </el-collapse>
            <div v-if="calc(f).missing && calc(f).missing.length" class="hint warn-hint">
              缺 {{ calc(f).missing.length }} 项未填，分数仅供参考
            </div>
            <div v-if="f.hint" class="hint">{{ f.hint }}</div>
          </div>

          <!-- 普通字段 -->
          <el-form-item v-else :label="f.label" :required="f.required" :error="errorFor[f.key]">
            <el-radio-group v-if="f.type === 'radio'" :model-value="val(f.key)" :disabled="readonly"
                            class="sev-group" @update:model-value="set(f.key, $event)">
              <el-radio v-for="o in f.options" :key="String(o.value)" :value="o.value" border
                        :class="o.severity ? `sev-${o.severity}` : ''">
                {{ o.label }}
              </el-radio>
            </el-radio-group>

            <el-checkbox-group v-else-if="f.type === 'checkbox_multi'" :model-value="Array.isArray(val(f.key)) ? val(f.key) : (f.key === 'tool' && val(f.key) ? [val(f.key)] : [])"
                               :disabled="readonly" class="sev-group" @update:model-value="set(f.key, $event)">
              <el-checkbox v-for="o in f.options" :key="o.value" :value="o.value" border>
                {{ o.label }}
              </el-checkbox>
            </el-checkbox-group>

            <el-checkbox v-else-if="f.type === 'checkbox'" :model-value="!!val(f.key)"
                         :disabled="readonly" @update:model-value="set(f.key, $event)">
              是
            </el-checkbox>

            <input v-else-if="f.type === 'number' && touchFriendly" class="native-number" type="number"
                   inputmode="decimal" :aria-label="f.label" :min="f.min" :max="f.max"
                   :step="['attempts','ids_n1','ids_n2','ids_n3'].includes(f.key) ? 1 : 'any'"
                   :value="val(f.key) ?? ''" :disabled="readonly || locked.includes(f.key)"
                   @input="set(f.key, $event.target.value === '' ? null : Number($event.target.value))" />
            <el-input-number v-else-if="f.type === 'number'" :model-value="val(f.key) ?? undefined"
                             :min="f.min" :max="f.max" :disabled="readonly" controls-position="right"
                             style="width: 180px" @update:model-value="set(f.key, $event ?? null)" />

            <el-date-picker v-else-if="f.type === 'date'" :model-value="val(f.key)" type="date"
                            value-format="YYYY-MM-DD" :disabled="readonly || locked.includes(f.key)" style="width: 180px"
                            @update:model-value="set(f.key, $event)" />

            <el-input v-else :model-value="val(f.key) ?? ''" :disabled="readonly || locked.includes(f.key)"
                      :class="{ mono: f.key === 'name_pinyin' || f.key === 'hospital_id' }"
                      style="max-width: 280px" @update:model-value="set(f.key, $event)" />

            <div v-if="f.unit" class="unit">{{ f.unit }}</div>
            <div v-if="f.hint" class="hint">{{ f.hint }}</div>
          </el-form-item>
        </template>
      </div>

      <el-alert v-if="sec.aside && visible(sec)" :title="sec.aside" type="info"
                :closable="false" class="aside" />
    </el-card>
  </div>
</template>

<style scoped>
.form { display: flex; flex-direction: column; gap: 14px; }
.fsec-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; font-size: 14px; }
.fsec-head.clickable { cursor: pointer; }
.fsec-note { margin-bottom: 14px; }
.fields { display: flex; flex-direction: column; }
.group { margin-bottom: 4px; }
.group-body {
  padding-left: 14px;
  border-left: 2px solid var(--el-color-primary-light-7);
  margin-bottom: 8px;
}
.grade {
  background: var(--cloud);
  border-radius: var(--r-lg);
  padding: 10px 12px 0;
  margin-bottom: 10px;
}
.legacy-grade { margin: 0 0 8px; color: var(--el-text-color-secondary); font-size: 13px; }
.matrix { display: flex; flex-direction: column; gap: 6px; width: 100%; }
.mrow { display: flex; align-items: center; gap: 10px; }
.mname { width: 84px; font-size: 13px; }

.calc {
  background: var(--cloud);
  border-radius: var(--r-lg);
  padding: 12px 14px;
  margin-bottom: 16px;
}
.calc-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--charcoal);
}
.calc-body { display: flex; align-items: baseline; gap: 10px; margin-top: 4px; }
.calc-body b { font-size: 21px; font-weight: 600; font-variant-numeric: tabular-nums; }
.calc-body b.ok { color: var(--el-color-success); }
.calc-body b.warn { color: var(--el-color-warning); }
.calc-body b.late { color: var(--el-color-danger); }
.calc-body b.muted { color: var(--graphite); font-size: 16px; }
.calc-note { font-size: 13px; color: var(--graphite); }
.calc-detail { margin-top: 4px; }
.dline {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  padding: 3px 0;
  border-bottom: 1px solid var(--hairline);
  font-size: 12.5px;
}
.hint { font-size: 11.5px; color: var(--graphite); line-height: 1.5; width: 100%; }
.warn-hint { color: var(--el-color-warning); font-weight: 600; }
.unit { font-size: 12px; color: var(--graphite); margin-left: 8px; }
.aside { margin-top: 10px; }
</style>

<style>
/* 严重度着色：Element Plus 的 border 型 radio/checkbox 选中后统一是主色，
   这里按临床轻/中/重改写。不加 scoped——要穿透到 Element Plus 的内部结构。 */
.sev-group .el-radio.is-bordered.is-checked,
.sev-group .el-checkbox.is-bordered.is-checked {
  border-color: var(--el-color-primary);
  background: var(--el-color-primary-light-9);
}

.sev-group .sev-mild.is-bordered.is-checked {
  border-color: var(--el-color-success-light-5);
  background: var(--el-color-success-light-9);
}
.sev-group .sev-mild.is-bordered.is-checked .el-radio__label,
.sev-group .sev-mild.is-bordered.is-checked .el-checkbox__label {
  color: var(--el-color-success);
}
.sev-group .sev-mild.is-bordered.is-checked .el-radio__inner,
.sev-group .sev-mild.is-bordered.is-checked .el-checkbox__inner {
  background: var(--el-color-success);
  border-color: var(--el-color-success);
}

.sev-group .sev-moderate.is-bordered.is-checked {
  border-color: var(--el-color-warning-light-5);
  background: var(--el-color-warning-light-9);
}
.sev-group .sev-moderate.is-bordered.is-checked .el-radio__label,
.sev-group .sev-moderate.is-bordered.is-checked .el-checkbox__label {
  color: var(--el-color-warning);
}
.sev-group .sev-moderate.is-bordered.is-checked .el-radio__inner,
.sev-group .sev-moderate.is-bordered.is-checked .el-checkbox__inner {
  background: var(--el-color-warning);
  border-color: var(--el-color-warning);
}

.sev-group .sev-severe.is-bordered.is-checked {
  border-color: var(--el-color-danger-light-5);
  background: var(--el-color-danger-light-9);
}
.sev-group .sev-severe.is-bordered.is-checked .el-radio__label,
.sev-group .sev-severe.is-bordered.is-checked .el-checkbox__label {
  color: var(--el-color-danger);
}
.sev-group .sev-severe.is-bordered.is-checked .el-radio__inner,
.sev-group .sev-severe.is-bordered.is-checked .el-checkbox__inner {
  background: var(--el-color-danger);
  border-color: var(--el-color-danger);
}

/* 选项很多，让它们自然换行而不是挤成一行 */
.sev-group.el-radio-group,
.sev-group.el-checkbox-group {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.sev-group .el-radio.is-bordered,
.sev-group .el-checkbox.is-bordered {
  margin: 0;
  height: auto;
  min-height: 32px;
  padding: 6px 12px 6px 10px;
  white-space: normal;
  line-height: 1.45;
}
</style>
