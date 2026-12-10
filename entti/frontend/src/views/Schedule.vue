<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { api, deleteCase, qs, today } from '../api.js'
import { confirmAction, toast, toastErr } from '../toast.js'
import { findPerson, loadRoster } from '../roster.js'
import RoomSelect from '../components/RoomSelect.vue'
import PersonPicker from '../components/PersonPicker.vue'
import SurgeryInput from '../components/SurgeryInput.vue'
import { registrationSelection, remainingDraftRows, reconcileDraftRows } from '../scheduleDraft.js'

const router = useRouter()
const route = useRoute()
const DATE_KEY = 'entti.schedule.date'
function initialDate() {
  if (typeof route.query.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(route.query.date)) return route.query.date
  try { const day = sessionStorage.getItem(DATE_KEY); if (/^\d{4}-\d{2}-\d{2}$/.test(day || '')) return day } catch {}
  return today()
}
const date = ref(initialDate()) // 仅日期留在浏览器；待登记内容保存于 NAS。
const rows = ref([])
const loading = ref(false)
const importing = ref(false)
const submitting = ref(false)
const fileInput = ref(null)
const portalExporting = ref(false)
async function exportPortal() {
  portalExporting.value = true
  try {
    const packet = await api.post(`/portal/export${qs({ date: date.value })}`)
    const url = URL.createObjectURL(new Blob([JSON.stringify(packet)], {type:'application/json'}))
    const link = document.createElement('a'); link.href = url
    link.download = 'ENT-TI_待填表单_' + date.value + '.entti.json'; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
    toast(`已导出 ${packet.payload.rows.length} 例，请带到外网网站导入`)
  } catch (e) { toastErr(e) }
  finally { portalExporting.value = false }
}

// registered 表示已有登记但内容不同，需要录入员核对后更新。
const blank = () => ({
  room: '', name: '', hospital_id: '', surgery_name: '', second_line: '', first_line: '',
  notes: [], registered: false, selected: false, prefill: {},
})
const FIELDS = ['room', 'name', 'hospital_id', 'surgery_name', 'second_line', 'first_line']
const draft = ref([blank()])
const draftDate = ref(date.value), draftRevision = ref(0), draftReady = ref(false)
const draftDirty = ref(false), draftSaving = ref(false), draftError = ref(''), dayLoading = ref(false)
let hydrating = false, draftSerial = 0, pendingSave, saveTimer, dayRequest = 0, conflict = false

const copyDraft = (items) => items.map((r) => ({
  ...Object.fromEntries(FIELDS.map((k) => [k, String(r[k] ?? '')])),
  notes: (r.notes || []).map(String), registered: !!r.registered, selected: r.selected === true,
  prefill: { ...(r.prefill || {}) },
}))
watch(draft, () => {
  if (hydrating || !draftReady.value) return
  draftSerial++; draftDirty.value = true
  clearTimeout(saveTimer)
  saveTimer = setTimeout(() => saveDraft(), 300)
}, { deep: true, flush: 'sync' })

async function saveDraft() {
  await nextTick()
  clearTimeout(saveTimer)
  if (pendingSave && !(await pendingSave)) return false
  if (!draftReady.value || conflict) return false
  if (!draftDirty.value) return true
  const serial = draftSerial, day = draftDate.value, revision = draftRevision.value
  const snapshot = copyDraft(draft.value)
  draftSaving.value = true
  pendingSave = (async () => {
    try {
      const saved = await api.put(`/schedule/draft${qs({ date: day })}`, { revision, rows: snapshot })
      draftRevision.value = saved.revision
      if (draftSerial === serial) draftDirty.value = false
      draftError.value = ''
      return true
    } catch (e) {
      draftError.value = e.message; conflict = e.status === 409
      return false
    } finally { draftSaving.value = false }
  })()
  const ok = await pendingSave
  pendingSave = null
  return ok && draftDirty.value ? saveDraft() : ok
}

async function loadDay(day) {
  const request = ++dayRequest, wasReady = draftReady.value
  dayLoading.value = true
  try {
    const [registered, saved] = await Promise.all([
      api.get(`/schedule${qs({ date: day })}`), api.get(`/schedule/draft${qs({ date: day })}`),
    ])
    if (request !== dayRequest) return false
    hydrating = true
    draft.value = saved.rows.length ? copyDraft(saved.rows) : [blank()]
    hydrating = false
    rows.value = registered; date.value = day; draftDate.value = day
    draftRevision.value = saved.revision; draftDirty.value = false; draftError.value = ''; conflict = false
    draftReady.value = true
    try { sessionStorage.setItem(DATE_KEY, day) } catch {}
    const reconciled = reconcileDraftRows(draft.value, registered)
    if (reconciled.removed || reconciled.rows.some((r, i) => r !== draft.value[i])) {
      draft.value = reconciled.rows.length ? reconciled.rows : [blank()]
      return await saveDraft()
    }
    return true
  } catch (e) {
    date.value = draftDate.value; draftReady.value = wasReady
    draftError.value = `待登记列表加载失败：${e.message}`
    toastErr(e)
    return false
  } finally { if (request === dayRequest) dayLoading.value = false }
}

async function changeDate(day) {
  if (!day) { date.value = draftDate.value; return }
  if (!draftReady.value) { await loadDay(day); return }
  if (!(await saveDraft())) {
    date.value = draftDate.value
    toast('当前待登记列表尚未保存，请先重试保存，再切换日期', 'warn')
    return
  }
  await loadDay(day)
}

async function reloadDraft() {
  if ((draftDirty.value || conflict) && !(await confirmAction(
    '重新加载会替换本页尚未保存的待登记内容，请先核对保留所需信息。继续吗？', '重新加载待登记列表'))) return
  await loadDay(draftDate.value)
}

function leaveGuard(e) {
  if (draftDirty.value || draftSaving.value || submitting.value || importing.value) {
    e.preventDefault(); e.returnValue = ''
  }
}
onBeforeRouteLeave(async () => {
  if (!draftReady.value && !draftDirty.value && !dayLoading.value) return
  if (submitting.value || importing.value || dayLoading.value) {
    toast('正在处理待登记列表，请稍后再切换页面', 'warn'); return false
  }
  if (!(await saveDraft())) {
    toast('待登记列表尚未保存，请先重试保存', 'warn'); return false
  }
})
onBeforeUnmount(() => { clearTimeout(saveTimer); window.removeEventListener('beforeunload', leaveGuard) })

async function load() {
  loading.value = true
  try {
    rows.value = await api.get(`/schedule${qs({ date: date.value })}`)
    const reconciled = reconcileDraftRows(draft.value, rows.value)
    if (draftReady.value && !conflict &&
        (reconciled.removed || reconciled.rows.some((r, i) => r !== draft.value[i]))) {
      draft.value = reconciled.rows.length ? reconciled.rows : [blank()]
      await saveDraft()
    }
  } catch (e) {
    toastErr(e)
  } finally {
    loading.value = false
  }
}

/* 住院号按原文保存，不清理空格或限制字符。 */
function problem(r) {
  if (!r.name.trim()) return '姓名必填'
  if (!r.second_line && !r.first_line) return '二线、一线至少填一个'
  return ''
}
const touched = (r) => FIELDS.some((k) => String(r[k] || '').trim())
const selection = computed(() => registrationSelection(draft.value))
const allChecked = computed(() => selection.value.checkedCount === draft.value.length)
const partlyChecked = computed(() => selection.value.checkedCount > 0 && !allChecked.value)
const validDraft = computed(() => selection.value.rows.filter((r) => !problem(r)))
const badDraft = computed(() => selection.value.rows.filter((r) => touched(r) && problem(r)))

function setAllChecked(checked) {
  for (const row of draft.value) row.selected = !!checked
}

const payload = (x, d) => ({
  date: d,
  room: x.room || null,
  name: x.name.trim(),
  hospital_id: String(x.hospital_id ?? '') || null,
  surgery_name: x.surgery_name || null,
  second_line: x.second_line || null,
  first_line: x.first_line || null,
})

async function submitDraft() {
  if (submitting.value) return
  if (!selection.value.checkedCount) {
    toast('请先勾选需要登记的病例，未勾选不会提交', 'warn')
    return
  }
  if (!validDraft.value.length) {
    toast(badDraft.value.length ? `没有可提交的行：${problem(badDraft.value[0])}` : '先录入至少一行', 'warn')
    return
  }
  if (!(await saveDraft())) { toast('待登记列表尚未保存，请先重试保存', 'warn'); return }
  const submitted = [...validDraft.value]
  const invalid = [...badDraft.value]
  submitting.value = true
  try {
    const r = await api.post(`/schedule/draft/register${qs({ date: draftDate.value })}`, {
      revision: draftRevision.value, indices: submitted.map((row) => draft.value.indexOf(row)),
    })
    toast(`新增 ${r.created} 条，更新 ${r.updated} 条` + (r.filled ? `（其中补上住院号 ${r.filled} 条）` : ''))
    for (const e of r.errors || []) {
      const previewRow = draft.value.indexOf(submitted[e.row - 1]) + 1
      toast(`第 ${previewRow || e.row} 行「${e.name || '未填姓名'}」：${e.message}`, 'warn')
    }
    // 只移除提交成功的行；未选中、字段不全和提交失败的行继续保留。
    const remaining = remainingDraftRows(draft.value, submitted, invalid, r.errors)
    hydrating = true
    draft.value = remaining.length ? remaining : [blank()]
    hydrating = false
    draftRevision.value = r.draft.revision; draftDirty.value = false
    await load()
  } catch (e) {
    if (e.status === 409) { draftError.value = e.message; conflict = true }
    toastErr(e)
  } finally {
    submitting.value = false
  }
}

function removeDraft(i) {
  draft.value.splice(i, 1)
  if (!draft.value.length) draft.value.push(blank())
}

/* 加载术前录入表：排班系统「导出预览 → 下载 → 术前录入表」导出的 xlsx。
 * 手术间（已按调房）、姓名、住院号、手术名称、二线、一线都由它带出，只生成录入草稿，
 * 核对后仍点「提交登记」才入库；当天已登记过的行提交时是更新，不会重复。 */
async function pickFile() {
  if (!(await saveDraft())) { toast('待登记列表尚未保存，请先重试保存', 'warn'); return }
  if (fileInput.value) fileInput.value.value = ''     // 同一个文件改完再选也要能触发 change
  fileInput.value?.click()
}

function onFile(ev) {
  const f = ev.target.files?.[0]
  if (f) loadFile(f, date.value, true)
}

async function loadFile(file, day, mayJump) {
  importing.value = true
  try {
    const r = await api.postFile(`/schedule/import${qs({ date: day, filename: file.name })}`, file)
    for (const w of r.warnings || []) toast(w, 'warn')
    if (!r.rows.length) {
      const other = (r.dates_found || []).filter((d) => d !== day)
      if (mayJump && other.length === 1 &&
          await confirmAction(`这份术前录入表是 ${other[0]} 的，不是 ${day}。切换到 ${other[0]} 并加载吗？`, '日期不一致')) {
        if (!(await loadDay(other[0]))) return
        await loadFile(file, other[0], false)
        return
      }
      toast(other.length
        ? `这份表里是 ${other.join('、')} 的手术，没有 ${day} 的。请先在右上角选好日期再加载`
        : '这份表里没有可带入的手术', 'warn')
      return
    }
    rows.value = await api.get(`/schedule${qs({ date: day })}`)
    const incoming = reconcileDraftRows(copyDraft(r.rows.map((x) => ({ ...blank(), ...x, selected: false }))), rows.value)
    if (!incoming.rows.length) {
      await load()
      toast(`这份表中的 ${incoming.removed} 条病例已登记且内容相同，已跳过；现有待登记内容继续保留`, 'info')
      return
    }
    if (draft.value.some(touched) && !(await confirmAction(
      `${day} 已有待登记内容，新文件会替换这一天的待登记列表。继续吗？`, '替换待登记列表'))) return
    draft.value = incoming.rows
    const saved = await saveDraft()
    const s = r.stats
    const bits = [`带入 ${incoming.rows.length} 台`]
    if (incoming.removed) bits.push(`已跳过 ${incoming.removed} 台内容相同的已登记病例`)
    if (s.other_date) bits.push(`另有 ${s.other_date} 台不是 ${day} 的，没有带入`)
    if (s.no_staff) bits.push(`${s.no_staff} 台没有二线/一线，需手选`)
    const updates = incoming.rows.filter((x) => x.registered).length
    if (updates) bits.push(`${updates} 台信息有变化，标为待更新，请核对后勾选`)
    toast(bits.join('；') + '。所有病例均未勾选，请手动勾选需要登记的病例后提交', s.no_staff ? 'warn' : 'success')
    if (!saved) toast('列表已加载到本页，但尚未保存到 NAS，请保留本页并重试保存', 'warn')
  } catch (e) {
    toastErr(e)
  } finally {
    importing.value = false
  }
}

async function toCase(row) {
  try {
    const c = await api.post('/cases', {
      name: row.name, hospital_id: row.hospital_id, surgery_date: row.date,
      surgery_name: row.surgery_name, room: row.room,
      second_line: row.second_line, first_line: row.first_line, schedule_id: row.id,
    })
    toast(`已建档 ${c.subject_code}`)
    router.push({ name: 'case', params: { id: c.id } })
  } catch (e) {
    toastErr(e)
  }
}

/* —— 编辑已提交的登记 —— */
const edit = reactive({ open: false, saving: false, id: null, hasCase: false, form: blank(), date: '' })

function startEdit(row) {
  Object.assign(edit, {
    open: true, saving: false, id: row.id, hasCase: !!row.case_id, date: row.date,
    form: {
      room: row.room || '', name: row.name || '', hospital_id: row.hospital_id || '',
      surgery_name: row.surgery_name || '', second_line: row.second_line || '', first_line: row.first_line || '',
    },
  })
}

async function saveEdit() {
  const why = problem(edit.form)
  if (why) { toast(why, 'warn'); return }
  edit.saving = true
  try {
    const result = await api.put(`/schedule/${edit.id}`, payload(edit.form, edit.date))
    edit.open = false
    toast((edit.hasCase ? '已保存，病例同步更新' : '已保存') + (result.media_renamed ? `，${result.media_renamed} 个归档文件已同步改名` : ''))
    if (edit.date !== date.value) toast(`这条登记已改到 ${edit.date}`, 'info')
    await load()
  } catch (e) {
    toastErr(e)
  } finally {
    edit.saving = false
  }
}

async function removeRow(row) {
  if (submitting.value) return
  if (!(await confirmAction(`撤销「${row.name} · ${row.hospital_id || '无住院号'}」的登记并退回 ${row.date} 待登记池？退回后默认不勾选。`, '撤销登记并退回'))) return
  submitting.value = true
  try {
    if (!(await saveDraft())) { toast('请先保存当前待登记内容后重试', 'warn'); return }
    await api.del(`/schedule/${row.id}`)
    toast('已撤销登记，病例已退回待登记池')
    await loadDay(draftDate.value)
  } catch (e) {
    toastErr(e)
  } finally { submitting.value = false }
}

/* 已建档的登记不能单独删，删的是病例——登记行随病例一起删掉 */
async function removeCaseRow(row) {
  if (submitting.value) return
  const ok = await confirmAction(
    `「${row.name} · ${row.hospital_id || '无住院号'}」已建档。删除会连同病例一起删掉，` +
      '术前登记信息会退回原日期的待登记池，默认不勾选；已填写的病例表单不会保留，图片和视频移入回收目录。',
    '删除病例并退回待登记池',
  )
  if (!ok) return
  submitting.value = true
  try {
    if (!(await saveDraft())) { toast('请先保存当前待登记内容后重试', 'warn'); return }
    await deleteCase(row.case_id)
    toast('病例已删除，术前登记信息已退回待登记池')
    await loadDay(draftDate.value)
  } catch (e) {
    toastErr(e)
  } finally { submitting.value = false }
}

const tierOf = (name) => findPerson(name)?.tier || ''

onMounted(() => {
  loadDay(date.value)
  window.addEventListener('beforeunload', leaveGuard)
  loadRoster().catch(toastErr)
})
</script>

<template>
  <div class="page-head">
    <div>
      <h1>术前登记</h1>
      <p class="sub">待登记病例按手术日期保留，切换日期后可继续处理。加载术前录入表后默认不勾选，请手动勾选本次需要登记的病例。</p>
    </div>
    <el-space>
      <el-date-picker :model-value="date" type="date" value-format="YYYY-MM-DD"
                      style="width: 150px" :disabled="submitting || importing || dayLoading || draftSaving" @update:model-value="changeDate" />
      <el-button :loading="importing" :disabled="submitting || dayLoading || !draftReady" @click="pickFile">加载术前录入表</el-button>
      <input ref="fileInput" type="file" accept=".xlsx,.xls" hidden @change="onFile" />
    </el-space>
  </div>

  <el-alert type="info" :closable="false" style="margin-bottom: 14px">
    <template #title>外网填写采用手动文件交接，内网无需联网</template>
    <span>提交登记后可直接导出当日已登记病例，再到外网网站导入填写。</span>
    <el-button :disabled="loading || !rows.length" :loading="portalExporting" @click="exportPortal">导出待填表单</el-button>
  </el-alert>
  <el-card shadow="never">
    <template #header>{{ date }} 已登记 {{ rows.length }} 台</template>

    <el-table v-loading="loading" :inert="submitting || dayLoading || importing" :data="rows" style="width: 100%">
      <template #empty>
        <el-empty description="这一天还没有登记。点右上角「加载术前录入表」整表带入，或在下方逐行录入" />
      </template>
      <el-table-column prop="room" label="手术间" width="86" class-name="mono">
        <template #default="{ row }">{{ row.room || '—' }}</template>
      </el-table-column>
      <el-table-column prop="name" label="姓名" width="100">
        <template #default="{ row }"><b>{{ row.name }}</b></template>
      </el-table-column>
      <el-table-column prop="hospital_id" label="住院号" width="110" class-name="mono">
        <template #default="{ row }">
          <span v-if="row.hospital_id" class="raw-id">{{ row.hospital_id }}</span>
          <el-tag v-else type="warning" size="small" effect="light">待补</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="surgery_name" label="手术名称" min-width="190">
        <template #default="{ row }">{{ row.surgery_name || '—' }}</template>
      </el-table-column>
      <el-table-column label="二线" width="88">
        <template #default="{ row }">
          <span :class="['who', tierOf(row.second_line)]">{{ row.second_line || '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="一线" width="88">
        <template #default="{ row }">
          <span :class="['who', tierOf(row.first_line)]">{{ row.first_line || '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="状态" width="86">
        <template #default="{ row }">
          <el-tag v-if="row.case_id" type="success" size="small" effect="light">已建档</el-tag>
          <el-tag v-else type="warning" size="small" effect="light">待建档</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="操作" width="196" align="right">
        <template #default="{ row }">
          <el-button size="small" @click="startEdit(row)">编辑</el-button>
          <template v-if="row.case_id">
            <el-button size="small"
                       @click="router.push({ name: 'case', params: { id: row.case_id } })">
              打开
            </el-button>
            <el-button size="small" text type="danger" @click="removeCaseRow(row)">删除</el-button>
          </template>
          <template v-else>
            <el-button size="small" type="primary" @click="toCase(row)">建档</el-button>
            <el-button size="small" text type="danger" @click="removeRow(row)">退回</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>
  </el-card>

  <el-card shadow="never" style="margin-top: 14px">
    <template #header>{{ draftDate }} {{ draft.some((r) => r.registered) ? '待登记 / 待更新病例' : '待登记病例' }}</template>

    <p class="selection-help">默认不勾选。请手动勾选需要登记的病例；未勾选时不能提交，也不会登记任何病例。</p>
    <p class="selection-help">内容相同的已登记病例自动跳过；需补住院号或信息有变化的病例标为“待更新”。</p>
    <div class="draft-status" role="status">
      <span v-if="dayLoading">正在加载待登记列表…</span>
      <span v-else-if="draftError" class="bad">{{ draftError }} 本页内容仍保留。</span>
      <span v-else-if="draftSaving || draftDirty">正在保存待登记列表…</span>
      <span v-else-if="draftReady">待登记列表已保存到 NAS，未提交的记录会继续保留。</span>
      <el-button v-if="draftError && !conflict && draftReady" size="small" @click="saveDraft">重试保存</el-button>
      <el-button v-if="draftError" size="small" @click="reloadDraft">重新加载已保存列表</el-button>
    </div>
    <el-table v-loading="submitting || dayLoading || importing" :inert="!draftReady || submitting || dayLoading || importing" :data="draft" style="width: 100%">
      <el-table-column width="56" align="center">
        <template #header>
          <el-checkbox :model-value="allChecked" :indeterminate="partlyChecked" :disabled="submitting"
                       aria-label="全选登记病例" @change="setAllChecked" />
        </template>
        <template #default="{ row }">
          <el-checkbox v-model="row.selected" :disabled="submitting"
                       :aria-label="`登记${row.name || '未填姓名'}`" />
        </template>
      </el-table-column>
      <el-table-column label="手术间" width="118">
        <template #default="{ row }"><RoomSelect v-model="row.room" /></template>
      </el-table-column>
      <el-table-column label="姓名" width="118">
        <template #header><span>姓名 <span class="req">*</span></span></template>
        <template #default="{ row }">
          <el-input v-model="row.name" size="small"
                    :class="{ 'is-bad': touched(row) && !row.name.trim() }" />
        </template>
      </el-table-column>
      <el-table-column label="住院号" width="130">
        <template #header><span>住院号 <span class="opt">选填</span></span></template>
        <template #default="{ row }">
          <el-input v-model="row.hospital_id" size="small" class="mono" placeholder="日间病人可空" />
        </template>
      </el-table-column>
      <el-table-column label="手术名称" min-width="190">
        <template #default="{ row }"><SurgeryInput v-model="row.surgery_name" /></template>
      </el-table-column>
      <el-table-column label="麻醉医生" align="center">
        <template #header><span>麻醉医生 <span class="opt">二线、一线至少填一个</span></span></template>
        <el-table-column label="二线" width="110">
          <template #default="{ row }">
            <PersonPicker v-model="row.second_line" line="second" placeholder="选择"
                          :invalid="touched(row) && !row.second_line && !row.first_line" />
          </template>
        </el-table-column>
        <el-table-column label="一线" width="110">
          <template #default="{ row }">
            <PersonPicker v-model="row.first_line" line="first" placeholder="选择"
                          :invalid="touched(row) && !row.second_line && !row.first_line" />
          </template>
        </el-table-column>
      </el-table-column>
      <el-table-column label="带入表单" width="158">
        <template #default="{ row }">
          <div class="small" v-if="Object.keys(row.prefill || {}).length">
            <div>{{ [row.prefill.sex === 'male' ? '男' : row.prefill.sex === 'female' ? '女' : '', row.prefill.age != null ? `${row.prefill.age} 岁` : ''].filter(Boolean).join(' · ') }}</div>
            <div>{{ [row.prefill.height_cm != null ? `${row.prefill.height_cm} cm` : '', row.prefill.weight_kg != null ? `${row.prefill.weight_kg} kg` : ''].filter(Boolean).join(' · ') }}</div>
            <el-tooltip v-if="row.prefill.diagnosis" :content="row.prefill.diagnosis"><span>含疾病诊断</span></el-tooltip>
          </div>
          <span v-else class="muted small">表单中手填</span>
        </template>
      </el-table-column>
      <el-table-column label="提示" width="120">
        <template #default="{ row }">
          <el-tooltip v-if="row.notes?.length || row.registered" placement="top-start">
            <template #content>
              <div v-for="n in row.notes" :key="n">{{ n }}</div>
              <div v-if="row.registered">已有登记，当前内容有变化；核对后勾选提交会更新原登记</div>
            </template>
            <span>
              <el-tag v-if="row.notes?.length" type="warning" size="small" effect="light">{{ row.notes.length }} 条提示</el-tag>
              <el-tag v-if="row.registered" type="info" size="small" effect="light">待更新</el-tag>
            </span>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column width="44" align="center">
        <template #default="{ $index }">
          <el-button size="small" text title="删掉这一行" :disabled="submitting" @click="removeDraft($index)">×</el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="foot">
      <el-button :disabled="submitting || importing || dayLoading || !draftReady" @click="draft.push(blank())">再加一行</el-button>
      <div class="spacer"></div>
      <span v-if="badDraft.length" class="bad small">{{ badDraft.length }} 行没填完：{{ problem(badDraft[0]) }}</span>
      <span class="muted small">已勾选 {{ selection.checkedCount }} / {{ draft.length }} 行 · 可提交 {{ validDraft.length }} 行</span>
      <el-button type="primary" :loading="submitting" :disabled="importing || dayLoading || !draftReady || !selection.checkedCount" @click="submitDraft">
        提交登记
      </el-button>
    </div>
    <el-alert type="info" :closable="false" class="note">
      <template #title>二线、一线至少填一个；住院号选填，按原文保存，支持字母、横线和空格</template>
      二线、一线点输入框从排班系统的名单里选，可敲拼音首字母快速检索（如 hy → 韩园）；名单里没有的人，在检索框输全名回车也能填。
      手术名称敲汉字或拼音首字母检索（如 bt → 扁桃体），空格隔开可多个词同时匹配；候选里没有的直接写，下次就能搜到。
      「加载术前录入表」读的是排班系统导出的 xlsx：在排班系统人员排班页点「导出预览」→「下载」→ 选「术前录入表」。
      手术间已按调房后的写，二线、一线、住院号、手术名称都会带出；局麻的手术不在表里。加载后默认全部不勾选，手动勾选需要登记的病例；未勾选任何病例时不会提交。缺的补上再提交，也可点右侧 × 移除一行。
      日间病人登记时还没有住院号，可以先空着，入院后在病例表单里补上，或手术当天重新加载一次术前录入表，系统会自动补齐。
      视频入库前必须有住院号：归档文件名由手术日期、姓名拼音和住院号组成。
    </el-alert>
  </el-card>

  <el-dialog v-model="edit.open" title="编辑登记" width="560" :close-on-click-modal="false">
    <el-alert v-if="edit.hasCase" type="info" :closable="false" class="mb"
              title="支持手动修改。保存后同步更新病例；修改姓名、住院号或手术日期时，已归档视频和图片会同步改名。住院号按原文保存，支持字母、横线和空格。" />
    <el-form label-width="72px" class="edit-form" @submit.prevent>
      <div class="grid">
        <el-form-item label="手术日期">
          <el-date-picker v-model="edit.date" type="date" value-format="YYYY-MM-DD" :clearable="false"
                          style="width: 100%" />
        </el-form-item>
        <el-form-item label="手术间"><RoomSelect v-model="edit.form.room" size="default" /></el-form-item>
        <el-form-item label="姓名" required>
          <el-input v-model="edit.form.name" :class="{ 'is-bad': !edit.form.name.trim() }" />
        </el-form-item>
        <el-form-item label="住院号">
          <el-input v-model="edit.form.hospital_id" class="mono" placeholder="日间病人可空" />
        </el-form-item>
      </div>
      <el-form-item label="手术名称"><SurgeryInput v-model="edit.form.surgery_name" size="default" /></el-form-item>
      <div class="grid">
        <el-form-item label="二线">
          <PersonPicker v-model="edit.form.second_line" line="second" placeholder="选择二线" size="default"
                        :invalid="!edit.form.second_line && !edit.form.first_line" />
        </el-form-item>
        <el-form-item label="一线">
          <PersonPicker v-model="edit.form.first_line" line="first" placeholder="选择一线" size="default"
                        :invalid="!edit.form.second_line && !edit.form.first_line" />
        </el-form-item>
      </div>
      <p v-if="problem(edit.form)" class="bad small">{{ problem(edit.form) }}</p>
    </el-form>
    <template #footer>
      <el-button @click="edit.open = false">取消</el-button>
      <el-button type="primary" :loading="edit.saving" :disabled="!!problem(edit.form)" @click="saveEdit">
        保存
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.foot { display: flex; align-items: center; gap: 10px; margin-top: 12px; flex-wrap: wrap; }
.selection-help { margin: 0 0 12px; color: var(--graphite); font-size: 13px; }
.draft-status { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; color: var(--graphite); font-size: 12.5px; }
.spacer { flex: 1; }
.small { font-size: 12.5px; }
.bad { color: var(--el-color-danger); }
.req { color: var(--el-color-danger); }
.opt { font-size: 11px; font-weight: 400; color: var(--graphite); }
.note { margin-top: 10px; }
.mb { margin-bottom: 12px; }
.who.senior { color: var(--primary-deep); }
.who.nurse { color: #1e7d32; }
.grid { display: grid; grid-template-columns: 1fr 1fr; column-gap: 12px; }
@media (max-width: 560px) { .grid { grid-template-columns: 1fr; } }
:deep(.is-bad .el-input__wrapper) { box-shadow: 0 0 0 1px var(--el-color-danger) inset; }
</style>
