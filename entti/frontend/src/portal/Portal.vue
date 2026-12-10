<script setup>
import { computed, onMounted, onBeforeUnmount, ref, nextTick } from 'vue'
import { Search, ArrowRight, Check, Download, Menu, Close, Refresh, CircleCheck } from '@element-plus/icons-vue'
import FormRenderer from '../components/FormRenderer.vue'

const me = ref(null), username = ref(''), password = ref(''), loginBusy = ref(false)
const schema = ref(null), rows = ref([]), activeId = ref(''), answers = ref({}), result = ref({ errors: [], scores: {} })
const date = ref(new Date().toLocaleDateString('sv-SE')), lastDate = ref(date.value), search = ref('')
const step = ref(0), dirty = ref(false), saving = ref(false), exporting = ref(false), loading = ref(false)
const error = ref(''), message = ref(''), railOpen = ref(false), loginError = ref('')
const authExpired = ref(false), reauthPassword = ref(''), reauthError = ref(''), conflict = ref(false)
const groups = [
  { name: '基本资料', note: '核对患者信息与基本测量', ids: ['demographics', 'airway_measurements'] },
  { name: '气道评估', note: '有无异常 · 条件展开 · 严重程度', ids: ['special_history', 'external_indicators', 'airway_disease', 'trauma', 'radiotherapy', 'clinical_signs', 'laryngoscopy'] },
  { name: '内镜与生理', note: '生理状态、TVE 与 DAPS', ids: ['physiology', 'tve_endoscopy', 'daps_inputs', 'scores'] },
  { name: '插管过程', note: '使用工具、过程与人为因素', ids: ['tool', 'process', 'human_factors'] },
  { name: '术后评价', note: 'IDS 客观评价与主观分级', ids: ['post_objective', 'post_subjective'] },
]
const active = computed(() => rows.value.find(r => r.id === activeId.value))
const shown = computed(() => rows.value.filter(r => [r.info.name, r.info.room, r.info.hospital_id, r.info.surgery_name].join(' ').toLowerCase().includes(search.value.toLowerCase())))
const currentSchema = computed(() => ({ ...schema.value, sections: (schema.value?.sections || []).filter(s => groups[step.value].ids.includes(s.id)).map(s => ({
  ...s, collapsible: false,
  // The fixed case banner already identifies the patient. Filename spelling is a NAS concern.
  fields: s.fields.filter(f => !['name', 'name_pinyin', 'surgery_date'].includes(f.key) &&
    (f.key !== 'hospital_id' || !active.value?.info.hospital_id)),
})) }))
const locks = computed(() => ['name', 'name_pinyin', 'surgery_date', ...(active.value?.info.hospital_id || active.value?.locked ? ['hospital_id'] : [])])
const savedCount = computed(() => rows.value.filter(r => r.dirty).length)
const completeCount = computed(() => rows.value.filter(r => r.editor && !r.computed.errors.length).length)
const clone = (value) => JSON.parse(JSON.stringify(value))
let saveTimer, computeTimer, pendingSave, serial = 0, computeSerial = 0, loadSerial = 0

async function api(path, body, method = 'GET') {
  const headers = { 'Content-Type': 'application/json' }
  if (me.value?.csrf) headers['X-CSRF-Token'] = me.value.csrf
  let response
  try { response = await fetch('/portal-api' + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) }) }
  catch { throw new Error('网络连接中断，未保存内容仍保留在本页。恢复连接后请点「保存草稿」。') }
  const data = await response.json()
  if (!response.ok) {
    if (response.status === 401 && me.value && path !== '/login') authExpired.value = true
    throw Object.assign(new Error(data.detail || '请求失败'), { status: response.status })
  }
  return data
}

async function login() {
  loginBusy.value = true; loginError.value = ''
  try {
    me.value = await api('/login', { display_name: username.value, password: password.value }, 'POST')
    password.value = ''
    await load()
  } catch (e) { loginError.value = e.message }
  finally { loginBusy.value = false }
}
async function load() {
  const requestId = ++loadSerial, day = date.value
  loading.value = true
  try {
    if (!schema.value) schema.value = await api('/schema')
    const received = await api('/cases?date=' + encodeURIComponent(day))
    if (requestId !== loadSerial) return
    rows.value = received
    lastDate.value = day
    activate(rows.value.find(r => r.id === activeId.value) || rows.value[0])
  } catch (e) {
    if (requestId === loadSerial) { date.value = lastDate.value; error.value = e.message }
  }
  finally { if (requestId === loadSerial) loading.value = false }
}
function activate(row) {
  clearTimeout(saveTimer); clearTimeout(computeTimer); ++computeSerial
  activeId.value = row?.id || ''; answers.value = clone(row?.answers || {})
  result.value = row?.computed || { errors: [], scores: {} }
  dirty.value = false; error.value = ''; message.value = ''; railOpen.value = false; conflict.value = false
}
async function switchCase(row) {
  if (loading.value) return
  if (row.id === activeId.value) { railOpen.value = false; return }
  if (!(await flush())) return
  activate(row)
}
async function changeDate() {
  if (!(await flush())) { date.value = lastDate.value; return }
  activeId.value = ''; step.value = 0; await load()
}
async function refresh() {
  if (!(await flush())) return
  await load()
}
function edit(next) {
  if (next.attempts !== answers.value.attempts && next.attempts != null && next.attempts !== '') next.ids_n1 = Math.max(0, Number(next.attempts)-1)
  else if (next.ids_n1 !== answers.value.ids_n1 && next.ids_n1 != null && next.ids_n1 !== '') next.attempts = Number(next.ids_n1)+1
  answers.value = next; dirty.value = true; serial++; message.value = ''
  clearTimeout(saveTimer); clearTimeout(computeTimer)
  const n = ++computeSerial, snapshot = clone(next)
  computeTimer = setTimeout(async () => {
    try { const r = await api('/compute', snapshot, 'POST'); if (n === computeSerial) result.value = r }
    catch (e) { if (n === computeSerial) error.value = e.message }
  }, 300)
  saveTimer = setTimeout(() => save(), 1000)
}
async function save() {
  await nextTick()
  clearTimeout(saveTimer)
  if (pendingSave) { await pendingSave; return !dirty.value }
  if (!dirty.value || !active.value) return true
  const current = active.value, revision = current.revision, captured = serial, capturedId = current.id
  const snapshot = clone(answers.value)
  saving.value = true
  pendingSave = (async () => {
    try {
      const saved = await api('/cases/' + capturedId, { answers: snapshot, revision }, 'PUT')
      const i = rows.value.findIndex(r => r.id === capturedId)
      if (i >= 0) rows.value[i] = saved
      if (activeId.value === capturedId && captured === serial) {
        dirty.value = false; result.value = saved.computed; error.value = ''; message.value = '已保存到网站'
      }
      return true
    } catch (e) { error.value = e.message; conflict.value = e.status === 409; return false }
    finally { saving.value = false }
  })()
  const ok = await pendingSave; pendingSave = null
  if (ok && dirty.value) saveTimer = setTimeout(() => save(), 300)
  return ok && !dirty.value
}
async function flush() {
  await nextTick()
  clearTimeout(saveTimer)
  if (pendingSave) await pendingSave
  if (dirty.value) return await save()
  return true
}
async function download() {
  if (!(await flush())) return
  exporting.value = true; error.value = ''
  try {
    const packet = await api('/export', { ids: rows.value.filter(r => r.dirty).map(r => r.id) }, 'POST')
    const blob = new Blob([JSON.stringify(packet)], { type: 'application/json;charset=utf-8' })
    const link = document.createElement('a'), url = URL.createObjectURL(blob)
    link.href = url; link.download = 'ENT-TI_已填表单_' + date.value + '.entti.json'; link.click()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
    message.value = `已导出 ${packet.payload.rows.length} 例。请在 NAS「数据入库 → 导入已填表单」选择此文件。`
  } catch (e) { error.value = e.message }
  finally { exporting.value = false }
}
const assignmentInput = ref(null), importing = ref(false), importError = ref(''), importMessage = ref('')
async function importFile(event) {
  const file = event.target.files?.[0]; event.target.value = ''
  if (!file || !(await flush())) return
  importing.value = true; importError.value = ''; importMessage.value = ''
  try {
    if (file.size > 5 * 1024 * 1024) throw new Error('文件不能超过 5 MiB')
    let packet
    try { packet = JSON.parse(await file.text()) } catch { throw new Error('请选择 NAS 导出的待填表单 .entti.json 文件') }
    const imported = await api('/import', packet, 'POST')
    if (imported.dates.length) date.value = imported.dates[0]
    await load()
    importMessage.value = `已导入 ${imported.accepted.length} 例；重复导入不会覆盖网站已保存的填写。`
  } catch (e) { importError.value = e.message }
  finally { importing.value = false }
}
async function logout() {
  if (!(await flush())) return
  try { await api('/logout', {}, 'POST'); me.value = null; rows.value = []; answers.value = {}; schema.value = null }
  catch (e) { error.value = e.message }
}
function navigateStep(index) {
  step.value = index
  window.scrollTo({ top: 0, behavior: 'smooth' })
}
async function reauthenticate() {
  reauthError.value = ''
  try {
    me.value = await api('/login', { display_name: me.value.name, password: reauthPassword.value }, 'POST')
    reauthPassword.value = ''; authExpired.value = false
    if (dirty.value) await save()
  } catch (e) { reauthError.value = e.message }
}
function backupDraft() {
  const content = { kind: 'unsaved-draft-reference-only', info: active.value.info, answers: answers.value }
  const url = URL.createObjectURL(new Blob([JSON.stringify(content,null,2)], {type:'application/json'}))
  const link = document.createElement('a'); link.href = url; link.download = 'ENT-TI_未保存草稿_仅供核对.json'; link.click()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}
async function reloadAfterConflict() {
  if (!window.confirm('将放弃本页尚未保存的修改，重新加载服务器版本。建议先下载草稿备份用于核对。继续吗？')) return
  clearTimeout(saveTimer); dirty.value = false; await load()
}
function missingFor(group) {
  const keys = new Set((schema.value?.sections || []).filter(s => group.ids.includes(s.id)).flatMap(s => s.fields.flatMap(f => [f.key, f.gate?.key, ...(f.items || []).map(i => i.grades?.key)])))
  return result.value.errors.filter(e => keys.has(e.field)).length
}
function guard(e) { if (dirty.value || saving.value) { e.preventDefault(); e.returnValue = '' } }
onMounted(async () => {
  window.addEventListener('beforeunload', guard)
  try { me.value = await api('/session'); await load() } catch (e) { if (e.status !== 401) loginError.value = e.message }
})
onBeforeUnmount(() => { clearTimeout(saveTimer); clearTimeout(computeTimer); window.removeEventListener('beforeunload', guard) })
</script>

<template>
  <div class="portal">
    <header class="masthead">
      <a class="brand" href="/" aria-label="ENT-TI 在线填写"><span class="brand-mark">E<span>+</span></span><span><strong>ENT-TI</strong><small>气管插管数据库 · 在线填写</small></span></a>
      <div v-if="me" class="account"><span class="online-dot"></span><span>{{ me.name }}</span><button class="text-button" @click="logout">退出</button></div>
      <span v-else class="mast-note">五官科医院 · 麻醉科</span>
    </header>

    <main v-if="!me" class="login-layout">
      <section class="login-intro"><div class="eyebrow">从术前登记，到完整记录</div><h1>随手填写，<br>每一例都有记录。</h1><p>在电脑、平板或手机上接着填写。<br>完成后导出表单，回到科室一键入库。</p><div class="workflow"><span>01 导入病例</span><ArrowRight/><span>02 在线填写</span><ArrowRight/><span>03 导出入库</span></div><small>沿用 ENT-TI 表单 9.16，评分由系统统一计算。</small></section>
      <form class="login-card" @submit.prevent="login"><span class="eyebrow">科室成员登录</span><h2>开始今天的记录</h2><p>填写姓名后，使用科室统一密码进入</p><label for="login-user">填写人姓名</label><input id="login-user" v-model="username" autocomplete="name" required placeholder="用于本次填写署名"><label for="login-password">科室访问密码</label><input id="login-password" v-model="password" type="password" autocomplete="current-password" required placeholder="输入科室统一密码"><p v-if="loginError" role="alert" class="error-text">{{ loginError }}</p><button class="primary-button login-submit" :disabled="loginBusy">{{ loginBusy ? '正在登录…' : '登录并填写' }}<ArrowRight/></button><small>请向科室管理员获取访问密码。共用设备填写后请退出。</small></form>
    </main>

    <template v-else>
      <section class="daybar"><div><div class="eyebrow">每日采集工作台</div><h1>在线填写 <span>{{ rows.length }} 例</span></h1><p>选一例，填一段。保存后可在另一台设备继续。</p></div><div class="day-actions"><label class="date-label">手术日期<input v-model="date" type="date" aria-label="手术日期" @change="changeDate"></label><button class="icon-button" aria-label="刷新病例" :disabled="loading || saving" @click="refresh"><Refresh/></button><input ref="assignmentInput" type="file" accept=".json,.entti.json" hidden @change="importFile"><button class="secondary-button import-assignment" :disabled="importing || loading || saving" @click="assignmentInput.click()">{{ importing ? '正在导入…' : '导入待填表单' }}</button><button class="primary-button export" :disabled="exporting || (!savedCount && !dirty)" @click="download"><Download/>{{ exporting ? '正在导出…' : '导出已填表单' }}</button></div></section>
      <div v-if="importError || importMessage" class="transfer-status">
        <div v-if="importError" role="alert" class="notice error transfer-notice">{{ importError }}</div>
        <div v-if="importMessage" role="status" class="notice success transfer-notice">{{ importMessage }}</div>
      </div>
      <div class="workspace">
        <button class="mobile-case-toggle" @click="railOpen = true"><Menu/>切换病例<span>{{ active?.info.name || '选择病例' }} · {{ active?.info.room || '—' }}</span></button>
        <div v-if="railOpen" class="rail-backdrop" @click="railOpen = false"></div>
        <aside class="case-rail" :class="{ open: railOpen }">
          <div class="rail-title"><h2>当日病例</h2><span>{{ completeCount }} 例已填齐</span><button class="rail-close icon-button" aria-label="关闭病例列表" @click="railOpen = false"><Close/></button></div>
          <label class="case-search"><Search/><input v-model="search" aria-label="查找病例" placeholder="姓名、住院号、手术间"></label>
          <div class="case-list"><button v-for="(row, i) in shown" :key="row.id" class="case-card" :class="{ selected: activeId === row.id }" @click="switchCase(row)"><div class="case-line"><span class="room">{{ row.info.room || '待定' }}</span><span class="case-state" :class="{ complete: row.dirty && !row.computed.errors.length }">{{ row.dirty ? (row.computed.errors.length ? '填写中' : '已填齐') : (row.editor ? '已回传' : '待填写') }}</span></div><strong>{{ row.info.name }}<Check v-if="activeId === row.id"/></strong><span class="raw-id">{{ row.info.hospital_id || '住院号待补' }}</span><small>{{ row.info.surgery_name || '手术名称待补' }}</small><span class="case-doctors">{{ [row.info.second_line, row.info.first_line].filter(Boolean).join(' / ') }}</span></button><p v-if="!shown.length" class="empty">{{ rows.length ? '没有匹配的病例' : '这一天还没有导入病例' }}</p></div>
          <div class="rail-foot"><CircleCheck/><span>只显示 NAS 已勾选登记的病例</span></div>
        </aside>

        <main v-if="active && schema" class="form-main">
          <section class="patient-banner"><div><span class="eyebrow">正在填写</span><h2>{{ active.info.name }}<span>{{ active.info.room }}</span></h2><p>{{ active.info.surgery_name || '手术名称待补' }}</p></div><div class="patient-id"><span>住院号</span><strong class="raw-id">{{ active.info.hospital_id || '待补' }}</strong></div></section>
          <div class="stepper" role="navigation" aria-label="表单章节"><button v-for="(group, i) in groups" :key="group.name" :class="{ active: step === i }" @click="navigateStep(i)"><span class="step-number">{{ i + 1 }}</span><span>{{ group.name }}</span><small v-if="missingFor(group)">{{ missingFor(group) }}</small><Check v-else/></button></div>
          <div v-if="error" role="alert" class="notice error"><strong>还没有保存成功</strong><span>{{ error }}</span><button @click="save">重试保存</button></div>
          <div v-if="message && !dirty" role="status" class="notice success"><Check/><span>{{ message }}</span></div>
          <div class="section-intro"><div><div class="eyebrow">步骤 {{ step+1 }} / 5</div><h2>{{ groups[step].name }}</h2><p>{{ groups[step].note }}</p></div><span class="missing-count">{{ missingFor(groups[step]) ? `本组还有 ${missingFor(groups[step])} 处待填` : '本组已填齐' }}</span></div>
          <div v-if="conflict" class="notice error"><span>有并发修改，需先核对。</span><button @click="backupDraft">下载本页草稿备份</button><button @click="reloadAfterConflict">重新加载服务器版本</button></div>
          <FormRenderer :model-value="answers" :schema="currentSchema" :errors="result.errors" :scores="result.scores" :locked="locks" :readonly="loading" touch-friendly @update:model-value="edit"/>
          <div class="form-help">允许先保存未填完整的表单。导入 NAS 后仍会显示缺项，图片和视频在 NAS 单独入库。</div>
          <footer class="savebar"><div class="save-status"><span class="online-dot" :class="{ pending: dirty || saving }"></span>{{ saving ? '正在保存…' : dirty ? '有修改待保存' : '已保存' }}<small>{{ result.errors.length ? `全表 ${result.errors.length} 处待填` : '全表已填齐' }}</small></div><div class="save-actions"><button class="secondary-button" :disabled="saving" @click="save">保存草稿</button><button v-if="step < 4" class="primary-button" @click="navigateStep(step+1)">下一步<ArrowRight/></button><button v-else class="primary-button" :disabled="exporting" @click="download">导出表单<Download/></button></div></footer>
        </main>
        <main v-else class="empty-state"><CircleCheck/><h2>导入待填写病例</h2><p>在 NAS「术前登记」导入术前录入表，<br>勾选提交后点「导出待填表单」，把文件带到这里导入。</p><button class="secondary-button" @click="refresh">刷新病例</button><div v-if="error" role="alert" class="error-text">{{ error }}</div></main>
      </div>
    </template>
    <el-dialog v-model="authExpired" title="会话已到期，重新输入科室密码" width="min(90vw, 420px)" :close-on-click-modal="false" :close-on-press-escape="false" :show-close="false">
      <p>本页未保存内容仍保留。登录后继续保存。</p>
      <el-input v-model="reauthPassword" type="password" placeholder="科室访问密码" show-password @keyup.enter="reauthenticate" />
      <p v-if="reauthError" class="error-text">{{ reauthError }}</p>
      <template #footer><el-button type="primary" @click="reauthenticate">重新登录并继续</el-button></template>
    </el-dialog>
    <footer class="site-foot">ENT-TI · 记录每一次气道管理<span v-if="schema">表单 {{ schema.version }}</span></footer>
  </div>
</template>
