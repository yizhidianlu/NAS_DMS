<script setup>
/* 手术名称：可快速检索 + 可手动填写。候选来自排班系统（术后麻醉库里的插管病例、术前原始表的
 * 全麻手术，近两万个名称）加上 ENT-TI 自己登记过的——新敲的名称下次就能检索到。
 * 敲汉字、全拼或拼音首字母都行（bt → 扁桃体，xwhj → 显微喉镜），空格分开的几个词要同时命中；
 * 候选里没有的照原样填进去即可，不用非选不可。名单在后端检索，每次只回前 50 条。 */
import { computed } from 'vue'
import { api, qs } from '../api.js'

const props = defineProps({
  modelValue: { type: String, default: '' },
  size: { type: String, default: 'small' },
})
const emit = defineEmits(['update:modelValue'])

const value = computed({
  get: () => props.modelValue || '',
  set: (v) => emit('update:modelValue', v ?? ''),
})

let seq = 0
async function fetch(query, cb) {
  const mine = ++seq
  try {
    const r = await api.get(`/surgery-names${qs({ q: query, limit: 50 })}`)
    if (mine === seq) cb(r.items || []) // 只认最后一次输入的结果，免得慢回来的旧结果盖掉新的
  } catch {
    cb([]) // 检索失败也不影响手动填写
  }
}
</script>

<template>
  <el-autocomplete
    v-model="value" :size="size" :fetch-suggestions="fetch" value-key="name" clearable
    :trigger-on-focus="true" :debounce="150" placement="bottom-start"
    placeholder="敲汉字或拼音首字母检索，也可直接填写" popper-class="surg-popper" class="surg-input"
  >
    <template #default="{ item }">
      <div class="surg-item">
        <span class="surg-name">{{ item.name }}</span>
        <span v-if="item.ours" class="surg-ours" title="本系统里登记过的次数">本系统 {{ item.ours }}</span>
        <span v-if="item.post_op" class="surg-count" title="术后麻醉库里做过气管插管的病例数">插管 {{ item.post_op }}</span>
        <span v-else-if="item.pre_op" class="surg-count" title="术前排班表里全麻手术出现的次数">术前 {{ item.pre_op }}</span>
      </div>
    </template>
  </el-autocomplete>
</template>

<style scoped>
.surg-input { width: 100%; }
</style>

<style>
/* 下拉层挂在 body 上 */
.surg-popper { min-width: 420px; max-width: 640px; }
.surg-item { display: flex; align-items: baseline; gap: 10px; }
.surg-name { flex: 1; min-width: 0; white-space: normal; line-height: 1.45; }
.surg-count, .surg-ours { flex: none; font-size: 11px; color: var(--graphite); font-variant-numeric: tabular-nums; }
.surg-ours { color: var(--el-color-primary); }
</style>
