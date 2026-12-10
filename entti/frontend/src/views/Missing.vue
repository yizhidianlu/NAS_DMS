<script setup>
/* 缺项漏项：取代原来的审核页。
 * 不需要谁去点「通过」——补齐之后自动从清单里消失。口径见后端 services/completeness.py。 */
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, qs } from '../api.js'
import { toast, toastErr } from '../toast.js'

const router = useRouter()
const route = useRoute()
const data = ref(null)
const loading = ref(false)
const f = reactive({ date_from: '', date_to: '', kind: '', doctor: '' })
for (const key of Object.keys(f)) if (typeof route.query[key] === 'string') f[key] = route.query[key]

const KINDS = [
  { code: 'unbuilt', label: '已登记未建档', hint: '这台手术的数据整个没采', tone: 'bad' },
  { code: 'no_hospital_id', label: '缺住院号', hint: '补上才能入库视频', tone: 'warn' },
  { code: 'no_video', label: '缺视频', hint: '视频还没入库', tone: 'warn' },
  { code: 'form', label: '表单没填完', hint: '未填写或必填项缺失', tone: 'warn' },
]
const TAG = { unbuilt: 'danger', no_hospital_id: 'warning', no_video: 'warning',
              form_empty: 'warning', form_incomplete: 'warning' }

const matches = (issue, kind) => (kind === 'form' ? issue.code.startsWith('form_') : issue.code === kind)

function countOf(kind) {
  const c = data.value?.counts || {}
  return kind === 'form' ? (c.form_empty || 0) + (c.form_incomplete || 0) : c[kind] || 0
}

async function load() {
  loading.value = true
  try {
    data.value = await api.get(`/missing${qs({ date_from: f.date_from, date_to: f.date_to })}`)
  } catch (e) {
    toastErr(e)
  } finally {
    loading.value = false
  }
}

const doctors = computed(() =>
  [...new Set((data.value?.items || []).flatMap((it) => [it.second_line, it.first_line]).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, 'zh-Hans-CN')),
)

const rows = computed(() =>
  (data.value?.items || []).filter(
    (it) =>
      (!f.kind || it.issues.some((i) => matches(i, f.kind))) &&
      (!f.doctor || it.second_line === f.doctor || it.first_line === f.doctor),
  ),
)

const filtered = computed(() => !!(f.kind || f.doctor || f.date_from || f.date_to))

function toggleKind(code) {
  f.kind = f.kind === code ? '' : code
}

/* 已登记未建档的，直接在这里建档并进入表单 */
async function build(it) {
  try {
    const c = await api.post('/cases', {
      name: it.name, hospital_id: it.hospital_id, surgery_date: it.date,
      surgery_name: it.surgery_name, room: it.room,
      second_line: it.second_line, first_line: it.first_line, schedule_id: it.schedule_id,
    })
    toast(`已建档 ${c.subject_code}`)
    router.push({ name: 'case', params: { id: c.id } })
  } catch (e) {
    toastErr(e)
  }
}

onMounted(load)
</script>

<template>
  <div class="page-head">
    <div>
      <h1>缺项漏项</h1>
      <p class="sub">
        所有还没补齐的数据：已登记未建档、缺住院号、缺视频、表单必填项没填。补齐后自动从这里消失。
        只统计手术日期在今天及以前的。
      </p>
    </div>
    <el-space wrap>
      <el-date-picker v-model="f.date_from" type="date" value-format="YYYY-MM-DD"
                      placeholder="手术日期从" style="width: 150px" @change="load" />
      <el-date-picker v-model="f.date_to" type="date" value-format="YYYY-MM-DD"
                      placeholder="到" style="width: 150px" @change="load" />
      <el-button :loading="loading" @click="load">刷新</el-button>
    </el-space>
  </div>

  <el-row :gutter="14" class="tiles">
    <el-col v-for="k in KINDS" :key="k.code" :xs="12" :sm="12" :lg="6">
      <el-card shadow="never" class="tile" :class="{ on: f.kind === k.code }"
               role="button" tabindex="0"
               @click="toggleKind(k.code)" @keyup.enter="toggleKind(k.code)">
        <div class="k">{{ k.label }}</div>
        <div class="v" :class="countOf(k.code) ? k.tone : 'ok'">{{ data ? countOf(k.code) : '—' }}</div>
        <div class="d">{{ f.kind === k.code ? '再点一下取消筛选' : k.hint }}</div>
      </el-card>
    </el-col>
  </el-row>

  <el-card shadow="never">
    <template #header>
      <div class="hd">
        <span v-if="data">
          待补 {{ rows.length }} 条
          <span class="muted small">· 已核对 {{ data.cases_checked }} 例病例，{{ data.cases_with_issues }} 例有缺项</span>
        </span>
        <el-select v-model="f.doctor" placeholder="全部医生（二线或一线）" filterable clearable size="small" style="width: 190px">
          <el-option v-for="d in doctors" :key="d" :label="d" :value="d" />
        </el-select>
      </div>
    </template>

    <el-table v-loading="loading" :data="rows" style="width: 100%">
      <template #empty>
        <el-empty v-if="data && !filtered" :image-size="70"
                  description="全部齐了：没有未建档的登记，所有病例都有住院号、视频，表单必填项也都填了" />
        <el-empty v-else-if="data" :image-size="70" description="当前筛选条件下没有待补项" />
      </template>
      <el-table-column label="手术日期" width="112" class-name="mono">
        <template #default="{ row }">{{ row.date }}</template>
      </el-table-column>
      <el-table-column label="患者" min-width="150">
        <template #default="{ row }">
          <b>{{ row.name }}</b>
          <div class="muted tiny">
            <template v-if="row.hospital_id"><span class="mono raw-id">{{ row.hospital_id }}</span></template>
            <template v-else>无住院号</template>
            <template v-if="row.room"> · {{ row.room }} 间</template>
            <template v-if="row.subject_code"> · <span class="mono">{{ row.subject_code }}</span></template>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="二线 / 一线" width="130">
        <template #default="{ row }">
          <template v-if="row.second_line || row.first_line">
            {{ row.second_line || '—' }} / {{ row.first_line || '—' }}
          </template>
          <template v-else>{{ row.anesthesiologist || '—' }}</template>
        </template>
      </el-table-column>
      <el-table-column label="缺什么" min-width="300">
        <template #default="{ row }">
          <div class="issues">
            <el-tag v-for="i in row.issues" :key="i.code" :type="TAG[i.code]" size="small" effect="light">
              {{ i.label }}
            </el-tag>
          </div>
          <template v-for="i in row.issues" :key="'f' + i.code">
            <div v-if="i.fields" class="fields">{{ i.fields.join('、') }}</div>
          </template>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="90" align="right">
        <template #default="{ row }">
          <el-button v-if="row.kind === 'schedule'" size="small" type="primary" @click="build(row)">
            建档
          </el-button>
          <el-button v-else size="small"
                     @click="router.push({ name: 'case', params: { id: row.case_id } })">
            去补
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </el-card>
</template>

<style scoped>
.tiles { margin-bottom: 14px; row-gap: 14px; }
.tile { cursor: pointer; transition: border-color 0.15s; }
.tile:hover, .tile:focus-visible { border-color: var(--el-color-primary); outline: none; }
.tile.on { border-color: var(--el-color-primary); box-shadow: inset 0 0 0 1px var(--el-color-primary); }
.tile .k { font-size: 12px; color: var(--graphite); font-weight: 600; }
.tile .v { font-size: 26px; font-weight: 600; font-variant-numeric: tabular-nums; margin-top: 2px; }
.tile .v.bad { color: var(--el-color-danger); }
.tile .v.warn { color: var(--el-color-warning); }
.tile .v.ok { color: var(--el-color-success); }
.tile .d { font-size: 12px; color: var(--graphite); }
.hd { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.small { font-size: 12.5px; }
.tiny { font-size: 11.5px; line-height: 1.55; }
.issues { display: flex; flex-wrap: wrap; gap: 5px; }
.fields { margin-top: 5px; font-size: 12px; line-height: 1.55; color: var(--graphite); }
</style>
