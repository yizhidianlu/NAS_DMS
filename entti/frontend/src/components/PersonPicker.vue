<script setup>
/* 二线 / 一线选择器。交互照排班系统的选人面板：点输入框弹出，顶上「（清空选择）」，
 * 按拼音首字母分组、右侧字母索引点了跳组，名字颜色同排班系统（蓝=主任/主治，黑=其他医生，绿=护理）。
 * 另加了排班系统没有的快速检索：敲拼音首字母（hy）、全拼（hanyuan）或汉字，回车选第一个。
 * 二线只列二线能力者、一线只列一线能力者；名单里确实没有的人（新来的），检索框里输全名回车也能填。 */
import { computed, nextTick, ref, watch } from 'vue'
import { findPerson, matchPerson, peopleFor } from '../roster.js'

const props = defineProps({
  modelValue: { type: String, default: '' },
  line: { type: String, required: true }, // 'second' | 'first'
  placeholder: { type: String, default: '' },
  invalid: { type: Boolean, default: false },
  size: { type: String, default: 'small' }, // small 用在表格行里，default 用在编辑框里
})
const emit = defineEmits(['update:modelValue'])

const open = ref(false)
const query = ref('')
const listEl = ref(null)
const searchEl = ref(null)

const filtered = computed(() => peopleFor(props.line).filter((p) => matchPerson(p, query.value)))
const groups = computed(() => {
  const m = new Map()
  for (const p of filtered.value) {
    if (!m.has(p.letter)) m.set(p.letter, [])
    m.get(p.letter).push(p)
  }
  return [...m.entries()].map(([letter, people]) => ({ letter, people })) // 后端已按 A–Z、「#」最后排好
})
const person = computed(() => (props.modelValue ? findPerson(props.modelValue) : null))
const outside = computed(() => !!props.modelValue && !person.value)

function pick(name) {
  emit('update:modelValue', (name || '').trim())
  open.value = false
}

function onEnter() {
  if (filtered.value.length) pick(filtered.value[0].name)
  else if (query.value.trim()) pick(query.value)
}

/* 量组容器而不是 sticky 的组标题：sticky 元素的位置会随滚动变，量它只能往下跳（排班系统踩过） */
function jump(letter) {
  const box = listEl.value
  const el = box?.querySelector(`[data-letter="${letter}"]`)
  if (box && el) box.scrollTop = el.offsetTop
}

watch(open, (v) => {
  if (!v) return
  query.value = ''
  nextTick(() => {
    searchEl.value?.focus()
    const cur = listEl.value?.querySelector('.pp-item.on')
    if (cur) listEl.value.scrollTop = cur.offsetTop - 40
  })
})
</script>

<template>
  <el-popover v-model:visible="open" trigger="click" placement="bottom-start" :width="272"
              popper-class="pp-popper" :show-arrow="false">
    <template #reference>
      <div class="pp-trigger" tabindex="0" role="button"
           :class="{ empty: !modelValue, bad: invalid, outside, large: size === 'default', [person?.tier || '']: true }"
           :title="outside ? '这个名字不在排班系统的名单里' : ''"
           @keydown.enter.prevent="open = true" @keydown.space.prevent="open = true">
        <span class="pp-val">{{ modelValue || placeholder }}</span>
        <span v-if="modelValue" class="pp-x" title="清空" @click.stop="pick('')">×</span>
      </div>
    </template>

    <div class="pp">
      <el-input ref="searchEl" v-model="query" size="small" clearable
                placeholder="拼音首字母、全拼或姓名，回车选第一个"
                @keydown.enter.prevent="onEnter" @keydown.esc="open = false" />
      <button type="button" class="pp-clear" @click="pick('')">（清空选择）</button>
      <div class="pp-body">
        <div ref="listEl" class="pp-list">
          <div v-for="g in groups" :key="g.letter" class="pp-group" :data-letter="g.letter">
            <div class="pp-head">{{ g.letter }}</div>
            <button v-for="p in g.people" :key="p.name + (p.site || '')" type="button"
                    class="pp-item" :class="[p.tier, { on: p.name === modelValue }]" @click="pick(p.name)">
              {{ p.name }}<small v-if="p.duplicate">{{ p.site }}</small>
            </button>
          </div>
          <div v-if="!groups.length" class="pp-empty">
            <template v-if="query.trim()">
              名单里没有「{{ query.trim() }}」。
              <button type="button" class="pp-use" @click="pick(query)">就填「{{ query.trim() }}」</button>
            </template>
            <template v-else>名单还没加载出来，稍后再试</template>
          </div>
        </div>
        <div v-if="groups.length > 1" class="pp-index">
          <button v-for="g in groups" :key="g.letter" type="button" @click="jump(g.letter)">{{ g.letter }}</button>
        </div>
      </div>
      <div class="pp-legend">
        <span class="senior">主任/主治</span> · <span class="doctor">其他医生</span> · <span class="nurse">护理</span>
      </div>
    </div>
  </el-popover>
</template>

<style scoped>
.pp-trigger {
  display: flex; align-items: center; gap: 4px; min-height: 24px; width: 100%;
  padding: 0 8px; box-sizing: border-box; cursor: pointer; font-size: 12px;
  background: var(--paper); border-radius: var(--el-border-radius-base);
  box-shadow: 0 0 0 1px var(--el-border-color) inset;
}
.pp-trigger.large { min-height: 32px; padding: 0 11px; font-size: 14px; }
.pp-trigger:hover, .pp-trigger:focus-visible { box-shadow: 0 0 0 1px var(--el-color-primary) inset; outline: none; }
.pp-trigger.bad { box-shadow: 0 0 0 1px var(--el-color-danger) inset; }
.pp-trigger.outside { box-shadow: 0 0 0 1px var(--el-color-warning) inset; }
.pp-val { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pp-trigger.empty .pp-val { color: var(--el-text-color-placeholder); }
.pp-trigger.senior .pp-val { color: var(--primary-deep); }
.pp-trigger.nurse .pp-val { color: #1e7d32; }
.pp-x { color: var(--graphite); padding: 0 2px; line-height: 1; }
.pp-x:hover { color: var(--el-color-danger); }
</style>

<style>
/* 弹出层挂在 body 上，不能用 scoped */
.pp-popper.el-popover.el-popper { padding: 8px; }
.pp { display: flex; flex-direction: column; gap: 6px; }
.pp-clear, .pp-use {
  font: inherit; font-size: 12.5px; text-align: left; cursor: pointer;
  border: 0; background: none; padding: 5px 8px; border-radius: var(--r-md); color: var(--graphite);
}
.pp-clear:hover, .pp-use:hover { background: var(--cloud); color: var(--ink); }
.pp-use { color: var(--el-color-primary); padding: 2px 0; }
.pp-body { display: flex; gap: 4px; }
.pp-list { position: relative; flex: 1; max-height: 300px; overflow-y: auto; }
.pp-head {
  position: sticky; top: 0; z-index: 1; padding: 3px 8px; font-size: 12px; font-weight: 700;
  color: var(--primary-deep); background: var(--cloud); border-top: 1px solid var(--hairline);
}
.pp-item {
  display: block; width: 100%; text-align: left; font: inherit; font-size: 13.5px; cursor: pointer;
  border: 0; background: none; padding: 5px 10px; color: var(--ink);
}
.pp-item.senior, .pp-legend .senior { color: var(--primary-deep); }
.pp-item.nurse, .pp-legend .nurse { color: #1e7d32; }
.pp-legend .doctor { color: var(--ink); }
.pp-item:hover { background: var(--el-color-primary-light-9); }
.pp-item.on { background: var(--el-color-primary-light-8); font-weight: 600; }
.pp-item small { margin-left: 6px; font-size: 11px; color: var(--graphite); font-weight: 400; }
.pp-empty { padding: 10px 8px; font-size: 12.5px; color: var(--graphite); line-height: 1.6; }
.pp-index { display: flex; flex-direction: column; max-height: 300px; overflow-y: auto; }
.pp-index button {
  font: inherit; font-size: 11.5px; font-weight: 600; color: var(--primary-deep); cursor: pointer;
  border: 0; background: none; padding: 1px 4px; border-radius: var(--r-sm);
}
.pp-index button:hover { background: var(--cloud); }
.pp-legend { font-size: 11px; color: var(--graphite); padding: 2px 4px 0; border-top: 1px solid var(--hairline); }
</style>
