<script>
// 仅保留刚打开病例的那一次检索。刷新或从侧栏重新进入时使用默认条件。
let returnToResults = null
</script>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs, session } from '../api.js'
import AdvancedCaseSearch from '../components/AdvancedCaseSearch.vue'

const router = useRouter()
const route = useRoute()
const position = window.history.state?.position
const previous = returnToResults && position === returnToResults.position
  && route.fullPath === returnToResults.path && session.operator === returnToResults.operator
  ? returnToResults : null
returnToResults = null
const tools = ref([])
const result = ref({ total: 0, items: [], page: 1, size: 30 })
const loading = ref(false)
const error = ref('')
const advanced = ref(null)
const filters = ref(previous?.filters || [])
const table = ref(null)
let requestId = 0
onBeforeUnmount(() => { requestId++ })

const defaults = {
  q: '', tool: '', subjective_grade: '', date_from: '', date_to: '',
  has_video: '', room: '', anesthesiologist: '', second_line: '', first_line: '', page: 1, size: 30,
  sort_by: '', sort_dir: '',
}
const f = reactive({ ...defaults })
for (const key of ['q','tool','date_from','date_to','room','anesthesiologist','second_line','first_line']) {
  if (typeof route.query[key] === 'string') f[key] = route.query[key]
}
if (['1','2','3'].includes(route.query.subjective_grade)) f.subjective_grade = Number(route.query.subjective_grade)
if (['true','false'].includes(route.query.has_video)) f.has_video = route.query.has_video
if (previous) Object.assign(f, previous.quick)
const initialSort = f.sort_by ? { prop: f.sort_by, order: f.sort_dir === 'asc' ? 'ascending' : 'descending' } : {}
let displayedQuick = null

async function run() {
  const id = ++requestId
  loading.value = true
  error.value = ''
  try {
    const quick = { ...f }
    const params = qs(quick)
    const data = filters.value.length
      ? await api.post(`/cases/search${params}`, { filters: filters.value })
      : await api.get(`/cases${params}`)
    if (id === requestId) {
      result.value = data
      displayedQuick = quick
    }
  } catch (e) {
    if (id === requestId) {
      error.value = e.message
      result.value = { total: 0, items: [], page: f.page, size: f.size }
    }
  } finally {
    if (id === requestId) loading.value = false
  }
}

function firstPage() {
  f.page = 1
  run()
}
function applyFilters(nextFilters) {
  filters.value = nextFilters
  firstPage()
}
function sortChanged({ prop, order }) {
  f.sort_by = order ? prop : ''
  f.sort_dir = order ? (order === 'ascending' ? 'asc' : 'desc') : ''
  firstPage()
}
function reset() {
  Object.assign(f, defaults)
  advanced.value.reset()
  filters.value = []
  table.value?.clearSort()
  run()
}

const toolLabel = (key) => (Array.isArray(key) ? key : key ? [key] : []).map(k => tools.value.find(t => t.key === k)?.value || k).join('、') || '—'

function exportCsv() {
  const head = ['脱敏编码', '姓名', '住院号', '手术日期', '手术名称', '工具', '尝试次数',
                '主观分级', '建议分级', 'IDS', '缺项', '视频数']
  const lines = result.value.items.map((c) => [
    c.subject_code, c.name, c.hospital_id ?? '', c.surgery_date, c.surgery_name || '',
    toolLabel(c.tools ?? c.tool), c.attempts ?? '', c.subjective_grade ?? '', c.suggested_grade ?? '',
    c.ids_score ?? '', c.issues.map((i) => i.label).join('、'), c.video_count,
  ])
  const csv = [head, ...lines]
    .map((r) => r.map((x) => `"${String(x).replaceAll('"', '""')}"`).join(','))
    .join('\r\n')
  // ﻿ 让 Excel 认出 UTF-8，否则中文全是乱码
  const blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `ENT-TI检索结果_${new Date().toLocaleDateString('sv-SE')}.csv`
  a.click()
  URL.revokeObjectURL(a.href)
}

function open(row) {
  if (Number.isInteger(position) && displayedQuick) {
    returnToResults = {
      position, path: route.fullPath, operator: session.operator, quick: displayedQuick,
      filters: filters.value, expanded: advanced.value.expanded,
    }
  }
  router.push({ name: 'case', params: { id: row.id } })
}

onMounted(async () => {
  run()
  try {
    tools.value = (await api.get('/dicts?type=tool')).tool || []
  } catch { tools.value = [] }
})
</script>

<template>
  <div class="page-head">
    <div>
      <h1>数据检索</h1>
      <p class="sub">姓名、拼音、住院号、术式、诊断全文检索，可多条件叠加筛选。</p>
    </div>
    <el-space>
      <el-button @click="reset">重置</el-button>
      <el-button :disabled="loading || !result.items.length" @click="exportCsv">导出本页 CSV</el-button>
    </el-space>
  </div>

  <el-card shadow="never">
    <el-input v-model="f.q" placeholder="姓名 / 拼音 / 住院号 / 术式 / 脱敏编码" clearable
              size="large" @keyup.enter="advanced.searchFromMain()">
      <template #append>
        <el-button type="primary" @click="advanced.searchFromMain()">查找</el-button>
      </template>
    </el-input>

    <div class="filters">
      <el-select v-model="f.tool" placeholder="全部工具" clearable style="width: 160px" @change="firstPage">
        <el-option v-for="t in tools" :key="t.key" :label="t.value" :value="t.key" />
      </el-select>
      <el-select v-model="f.subjective_grade" placeholder="全部分级" clearable style="width: 180px" @change="firstPage">
        <el-option label="1 级 · 常规工具" :value="1" />
        <el-option label="2 级 · 高阶或联合工具" :value="2" />
        <el-option label="3 级 · 清醒插管" :value="3" />
      </el-select>
      <el-select v-model="f.has_video" placeholder="视频" clearable style="width: 120px" @change="firstPage">
        <el-option label="有视频" value="true" />
        <el-option label="缺视频" value="false" />
      </el-select>
      <el-date-picker v-model="f.date_from" type="date" placeholder="起始日期"
                      value-format="YYYY-MM-DD" style="width: 150px" @change="firstPage" />
      <el-date-picker v-model="f.date_to" type="date" placeholder="截止日期"
                      value-format="YYYY-MM-DD" style="width: 150px" @change="firstPage" />
      <el-input v-model="f.room" placeholder="手术间" clearable style="width: 130px" @change="firstPage" />
      <el-input v-model="f.anesthesiologist" placeholder="医生（二线或一线）" clearable style="width: 180px" @change="firstPage" />
      <el-tag v-if="f.second_line" closable @close="f.second_line = ''; firstPage()">二线：{{ f.second_line }}</el-tag>
      <el-tag v-if="f.first_line" closable @close="f.first_line = ''; firstPage()">一线：{{ f.first_line }}</el-tag>
    </div>
    <AdvancedCaseSearch ref="advanced" :filters="filters" :initially-open="previous?.expanded" @apply="applyFilters" />
  </el-card>

  <el-card shadow="never" style="margin-top: 14px">
    <template #header>{{ error ? '检索结果' : `共 ${result.total} 条` }}</template>

    <el-table ref="table" v-loading="loading" :data="result.items" :default-sort="initialSort" style="width: 100%" row-key="id"
              @row-click="open" @sort-change="sortChanged">
      <template #empty>
        <el-empty v-if="error" :description="error"><el-button @click="run">重新检索</el-button></el-empty>
        <el-empty v-else description="没有匹配的病例，换个关键词或点「重置」清掉筛选条件" />
      </template>

      <el-table-column label="姓名" min-width="120">
        <template #default="{ row }">
          <b>{{ row.name }}</b>
          <div class="mono tiny muted">{{ row.name_pinyin }}</div>
        </template>
      </el-table-column>
      <el-table-column prop="hospital_id" label="住院号" width="110" class-name="mono">
        <template #default="{ row }">
          <span v-if="row.hospital_id" class="raw-id">{{ row.hospital_id }}</span>
          <el-tag v-else type="warning" size="small" effect="light">待补</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="surgery_date" label="手术日期" width="115" sortable="custom" class-name="mono" />
      <el-table-column label="工具" min-width="130">
        <template #default="{ row }">{{ toolLabel(row.tools ?? row.tool) }}</template>
      </el-table-column>
      <el-table-column prop="attempts" label="次数" width="80" align="right" sortable="custom" class-name="mono">
        <template #default="{ row }">{{ row.attempts ?? '—' }}</template>
      </el-table-column>
      <el-table-column prop="ids_score" label="IDS" width="80" align="right" sortable="custom" class-name="mono">
        <template #default="{ row }">{{ row.ids_score ?? '—' }}</template>
      </el-table-column>
      <el-table-column label="分级" width="90">
        <template #default="{ row }">
          <el-tag v-if="row.subjective_grade" size="small" effect="light"
                  :type="row.subjective_grade === 1 ? 'success' : row.subjective_grade === 2 ? 'warning' : 'danger'">
            {{ row.subjective_grade }} 级
          </el-tag>
          <span v-else class="muted">—</span>
        </template>
      </el-table-column>
      <el-table-column label="视频" width="110">
        <template #default="{ row }">
          <el-tag v-if="!row.video_count" type="danger" size="small" effect="light">缺</el-tag>
          <el-tag v-else type="success" size="small" effect="light">{{ row.video_count }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="图片" width="70">
        <template #default="{ row }">{{ row.image_count || 0 }}</template>
      </el-table-column>
      <el-table-column label="数据" width="110">
        <template #default="{ row }">
          <el-tag v-if="row.complete" type="success" size="small" effect="light">齐全</el-tag>
          <el-tooltip v-else :content="row.issues.map((i) => i.label).join('、')" placement="top">
            <el-tag type="warning" size="small" effect="light">缺 {{ row.issues.length }} 类</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination v-if="result.total > result.size" class="pager" layout="prev, pager, next, total"
                   :total="result.total" :page-size="result.size" :current-page="f.page"
                   @current-change="((p) => { f.page = p; run() })" />
  </el-card>
</template>

<style scoped>
.filters { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.tiny { font-size: 11px; }
.pager { margin-top: 14px; justify-content: center; }
:deep(.el-table__row) { cursor: pointer; }
</style>
