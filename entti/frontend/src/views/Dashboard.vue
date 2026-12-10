<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { api, fmtBytes, qs, today } from '../api.js'
import StatBars from '../components/StatBars.vue'

echarts.use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const router = useRouter()
const data = ref(null), loading = ref(false), error = ref('')
const range = ref([]), activePreset = ref('30'), role = ref('total'), pendingOpen = ref(false)
const trendEl = ref(null), growthEl = ref(null)
let charts = [], observer, requestId = 0
const percent = v => v == null ? '—' : `${v}%`
const addDays = (day, n) => { const d = new Date(`${day}T12:00:00`); d.setDate(d.getDate() + n); return d.toLocaleDateString('sv-SE') }
const query = computed(() => ({ date_from: data.value?.scope.date_from, date_to: data.value?.scope.date_to }))
const t = computed(() => data.value?.totals || {})
const doctorRows = computed(() => (data.value?.doctors || []).filter(d => d[role.value] > 0).slice().sort((a,b) => b[role.value] - a[role.value]))
const missing = computed(() => [
  { label: '已登记未建档', n: t.value.unbuilt, kind: 'unbuilt' },
  { label: '缺视频', n: t.value.missing_video, kind: 'no_video' },
  { label: '缺住院号', n: t.value.missing_id, kind: 'no_hospital_id' },
  { label: '表单待补齐', n: t.value.form_missing, kind: 'form' },
])
function search(extra = {}) { router.push({ name: 'search', query: { ...query.value, ...extra } }) }
function goMissing(kind = '') { router.push({ name: 'missing', query: { ...query.value, kind } }) }
function goDoctor(name) { search(role.value === 'total' ? { anesthesiologist: name } : { [role.value === 'second' ? 'second_line' : 'first_line']: name }) }
function preset(key) {
  activePreset.value = key
  const end = today(), weekday = (new Date(`${end}T12:00:00`).getDay() + 6) % 7
  const start = key === 'today' ? end : key === 'week' ? addDays(end, -weekday) : key === 'month' ? `${end.slice(0,7)}-01` : addDays(end, 1 - Number(key))
  range.value = [start, end]; load()
}
async function load() {
  if (!range.value?.[0] || !range.value?.[1]) { error.value = '请选择完整的日期范围'; return }
  const id = ++requestId
  loading.value = true; error.value = ''
  try {
    const result = await api.get(`/stats/dashboard${qs({date_from: range.value[0], date_to: range.value[1]})}`)
    if (id !== requestId) return
    data.value = result
    await nextTick()
    if (id !== requestId) return
    draw()
  } catch (e) { if (id === requestId) error.value = e.message }
  finally { if (id === requestId) loading.value = false }
}
function draw() {
  observer?.disconnect(); charts.forEach(c => c.dispose()); charts = []
  const rows = data.value.trend.rows
  const common = {
    color: ['#024ad8','#7895bd','#2f7d52'], textStyle: { fontFamily: 'sans-serif', fontSize: 12 },
    tooltip: { trigger: 'axis', renderMode: 'richText' }, grid: { left: 44, right: 18, top: 16, bottom: 62 },
    legend: { bottom: 0, itemWidth: 14, itemHeight: 8 },
    xAxis: { type: 'category', data: rows.map(r => r.date.slice(5)), axisTick: {show:false}, axisLine: {lineStyle:{color:'#dce2e9'}} },
    yAxis: { type: 'value', minInterval: 1, splitLine: {lineStyle:{color:'#eef1f5'}} },
  }
  if (trendEl.value) {
    const chart = echarts.init(trendEl.value)
    chart.setOption({...common, series: [
      {name:'已登记',type:'bar',barMaxWidth:16,data:rows.map(r=>r.registered)},
      {name:'已建档',type:'bar',barMaxWidth:16,data:rows.map(r=>r.cases)},
      {name:'当前齐全',type:'line',symbolSize:5,data:rows.map(r=>r.complete)},
    ]}); charts.push(chart)
  }
  if (growthEl.value) {
    const chart = echarts.init(growthEl.value)
    chart.setOption({...common, color:['#024ad8','#54a4a1'], yAxis:{...common.yAxis,minInterval:0,axisLabel:{formatter:v=>`${v} MB`}},
      series:[['视频','video_bytes'],['图片','image_bytes']].map(([name,key])=>({name,type:'bar',stack:'bytes',barMaxWidth:24,data:rows.map(r=>+(r[key]/1048576).toFixed(3))})),
    }); charts.push(chart)
  }
  observer = new ResizeObserver(() => charts.forEach(c => c.resize()))
  for (const el of [trendEl.value,growthEl.value]) if(el) observer.observe(el)
}
onMounted(() => preset('30'))
onBeforeUnmount(() => { requestId++; observer?.disconnect(); charts.forEach(c=>c.dispose()) })
</script>

<template>
  <div class="dashboard">
    <div class="page-head"><div><h1>统计面板</h1><p class="sub">工作量、数据进度与样本构成 · 点击数字或分布查看明细</p></div><el-button :loading="loading" @click="load">刷新统计</el-button></div>
    <div class="scope-bar">
      <div class="presets"><button v-for="p in [['today','今日'],['week','本周'],['month','本月'],['30','近30天'],['90','近90天']]" :key="p[0]" :class="{on: activePreset === p[0]}" @click="preset(p[0])">{{ p[1] }}</button></div>
      <div class="date-controls"><span>手术日期</span><el-date-picker v-model="range" type="daterange" value-format="YYYY-MM-DD" start-placeholder="起始日期" end-placeholder="截止日期" range-separator="至" :clearable="false" @change="activePreset = ''" /><el-button type="primary" :loading="loading" @click="load">应用</el-button></div>
    </div>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" class="error" />
    <div v-if="!data && loading" class="initial-loading">正在汇总统计…</div>
    <template v-if="data">
      <div class="scope-caption">当前结果：{{ data.scope.date_from }} 至 {{ data.scope.date_to }} · {{ data.scope.days }} 天<span v-if="loading"> · 正在刷新，以下为上次结果</span><span v-if="t.future_cases || t.future_unbuilt"> · 含未来病例 {{ t.future_cases }} 例、未来待建档 {{ t.future_unbuilt }} 台；不计入缺项与齐全率</span></div>
      <div class="metrics">
        <button class="metric" @click="search()"><span>已建档病例 ↗</span><strong>{{ t.cases }}<small>例</small></strong><em>较前 {{ data.scope.days }} 天 {{ t.delta_cases > 0 ? '+' : '' }}{{ t.delta_cases }} 例 · {{ t.change_pct == null ? '前期无病例' : percent(t.change_pct) }}</em></button>
        <div class="metric"><span>数据齐全</span><strong class="green">{{ t.complete }}<small>/ {{ t.due_cases }} 例</small></strong><em>齐全率 {{ percent(t.completion_pct) }} · 截至今日病例</em></div>
        <button class="metric" @click="goMissing()"><span>待处理缺项 ↗</span><strong :class="{'amber': t.incomplete + t.unbuilt}">{{ t.incomplete + t.unbuilt }}<small>条</small></strong><em>{{ t.unbuilt }} 台未建档 · {{ t.incomplete }} 例需补齐</em></button>
        <button class="metric" @click="pendingOpen = true"><span>待登记池 ↗</span><strong>{{ t.pending }}<small>条</small></strong><em>另有 {{ t.pending_updates }} 条已登记待更新</em></button>
        <div class="metric"><span>主观 2 / 3 级</span><strong>{{ t.difficult }}<small>例</small></strong><em>占已分级 {{ percent(t.difficult_pct) }} · 已分级 {{ t.grade_known }} 例</em></div>
        <div class="metric"><span>一次插管占比</span><strong>{{ percent(t.single_attempt_pct) }}</strong><em>{{ t.single_attempt }} / {{ t.attempts_known }} 例已填次数</em></div>
      </div>
      <div class="panel-grid main-grid">
        <section class="panel"><div class="panel-head"><h2>工作量趋势</h2><span>{{ data.trend.unit === 'day' ? '按日' : '按周' }}汇总</span></div><div class="summary-line"><span>已登记 <b>{{ t.registered }}</b> 台</span><span>已建档 <b>{{ t.cases }}</b> 例</span><span>当前齐全 <b>{{ t.complete }}</b> 例</span></div><div ref="trendEl" class="chart" role="img" aria-label="按手术日期汇总的登记、建档和当前齐全例数趋势"></div><p class="note">按手术日期归组；“当前齐全”是当前状态，非当天完成量。前期：{{ data.scope.previous_from }} 至 {{ data.scope.previous_to }}，{{ t.previous_cases }} 例。</p></section>
        <section class="panel"><div class="panel-head"><h2>待办与数据进度</h2><button class="text-link" @click="goMissing()">查看缺项 →</button></div><div class="completion"><span>已建档病例齐全率</span><b>{{ percent(t.completion_pct) }}</b></div><div class="progress"><i :style="{width:`${t.completion_pct || 0}%`}"></i></div><div class="issue-grid"><button v-for="m in missing" :key="m.kind" @click="goMissing(m.kind)"><span>{{ m.label }}</span><b :class="{amber:m.n}">{{ m.n }}<small> ↗</small></b></button></div><p class="note">齐全需有住院号、视频且表单必填项完整。各类缺项可重叠；未来病例不列为缺项。</p><details v-if="data.missing_fields.length"><summary>已开始填写的表单 · 常见缺填项</summary><div class="field-tags"><span v-for="f in data.missing_fields" :key="f.key">{{ f.label }} <b>{{ f.count }}</b></span></div></details></section>
      </div>
      <div class="panel-grid distributions">
        <section class="panel"><div class="panel-head"><h2>工具分布</h2><span>多选分别计数 · {{ t.cases }} 例</span></div><StatBars :rows="data.distributions.tools" clickable @select="key=>search({tool:key})" /></section>
        <section class="panel"><div class="panel-head"><h2>主观分级</h2><span>按全部病例占比</span></div><StatBars :rows="data.distributions.grades" clickable @select="key=>search({subjective_grade:key})" /><p class="note">未分级 {{ t.cases - t.grade_known }} 例；2 / 3 级占比仅以已分级病例为分母。</p></section>
        <section class="panel"><div class="panel-head"><h2>年龄与性别</h2><span>未填写单列</span></div><div class="sex-row"><span v-for="s in data.distributions.sex" :key="s.key">{{ s.label }} <b>{{ s.count }}</b><small>{{ s.pct }}%</small></span></div><StatBars :rows="data.distributions.ages" /><p class="note">年龄单位：岁 · 分布百分比以全部病例为分母。</p></section>
      </div>
      <div class="panel-grid main-grid">
        <section class="panel"><div class="panel-head"><h2>医生参与情况</h2><el-radio-group v-model="role" size="small"><el-radio-button value="total">总参与</el-radio-button><el-radio-button value="second">二线</el-radio-button><el-radio-button value="first">一线</el-radio-button></el-radio-group></div><div class="table-scroll doctor-table"><table><thead><tr><th>医生</th><th>总参与</th><th>二线</th><th>一线</th><th>当前齐全 / 到期</th><th>齐全率</th></tr></thead><tbody><tr v-for="d in doctorRows" :key="d.name"><td><button class="text-link" @click="goDoctor(d.name)">{{ d.name }} ↗</button></td><td>{{ d.total }}</td><td>{{ d.second }}</td><td>{{ d.first }}</td><td>{{ d.complete }} / {{ d.due }}</td><td>{{ percent(d.completion_pct) }}</td></tr><tr v-if="!doctorRows.length"><td colspan="6" class="empty">暂无医生参与记录</td></tr></tbody></table></div><p class="note">按所选角色排序及跳转。同人兼任二线、一线时，总参与只计一次；齐全率按其全部参与的截至今日病例计算。两栏均未填：{{ data.doctor_unknown }} 例。</p></section>
        <section class="panel"><div class="panel-head"><h2>手术间分布</h2><span>{{ data.distributions.rooms.length }} 组</span></div><div class="room-bars"><StatBars :rows="data.distributions.rooms" clickable @select="key=>search({room:key})" /></div><p class="note">取病例当前保存的手术间，点击可查看对应病例。</p></section>
      </div>
      <section class="panel weekly-panel"><div class="panel-head"><h2>每周工具采集进度</h2><span>每种工具每周目标 {{ data.weekly.target }} 例</span></div><div class="table-scroll weekly-table"><table><thead><tr><th>手术日期 / 周</th><th v-for="tool in data.weekly.tools" :key="tool.key">{{ tool.label }}</th></tr></thead><tbody><tr v-for="w in data.weekly.rows" :key="w.start"><td>{{ w.start.slice(5) }}—{{ w.end.slice(5) }}<small v-if="!w.full_week" class="partial">部分周 / 进行中</small></td><td v-for="tool in data.weekly.tools" :key="tool.key" :class="{short:w.full_week && tool.key && (w.counts[tool.key] || 0)<data.weekly.target}"><button v-if="tool.key" class="count-link" @click="search({tool:tool.key,date_from:w.start,date_to:w.end})">{{ w.counts[tool.key] || 0 }}</button><span v-else>{{ w.counts[tool.key] || 0 }}</span></td></tr></tbody></table></div><p class="note">仅完整且已结束的周标出低于目标的数量；部分周与本周只显示进度。未填写工具不判断目标；同一病例所选各工具分别计1例。</p></section>
      <div class="panel-grid main-grid">
        <section class="panel"><div class="panel-head"><h2>媒体入库增长</h2><span>按入库日期 · {{ data.trend.unit === 'day' ? '日' : '周' }}汇总</span></div><div class="summary-line"><span>新增视频 <b>{{ data.media.added_videos }}</b> 段</span><span>新增图片 <b>{{ data.media.added_images }}</b> 张</span><span>新增文件 <b>{{ fmtBytes(data.media.added_bytes) }}</b></span></div><div ref="growthEl" class="chart" role="img" aria-label="按实际入库日期统计视频和图片文件体积增长"></div><p class="note">使用相同日期范围，按实际入库日期统计所有病例的现存文件；不是净磁盘增长，不含已删除文件。</p></section>
        <section class="panel"><div class="panel-head"><h2>媒体与存储</h2><span>病例范围 + 当前磁盘</span></div><div class="media-stats"><div><span>视频</span><b>{{ data.media.videos }} <small>段</small></b><em>{{ fmtBytes(data.media.video_bytes) }}</em></div><div><span>图片</span><b>{{ data.media.images }} <small>张</small></b><em>{{ fmtBytes(data.media.image_bytes) }}</em></div><div><span>视频总时长</span><b>{{ (data.media.duration_seconds / 60).toFixed(1) }} <small>分钟</small></b><em>{{ data.media.duration_known }} 段时长已知</em></div></div><p class="note">上方媒体属于所选手术日期的病例，视频与图片分别统计。</p><div class="disk"><div class="completion"><span>归档所在磁盘已用</span><b>{{ percent(data.storage.used_pct) }}</b></div><div class="progress disk-progress"><i :style="{width:`${data.storage.used_pct || 0}%`}"></i></div><div class="disk-numbers"><span>可用 <b>{{ fmtBytes(data.storage.free) }}</b></span><span>总计 {{ fmtBytes(data.storage.total) }}</span></div><p class="note">整个磁盘的实时容量，包含其他目录占用；不是 ENT-TI 专用配额。</p></div></section>
      </div>
      <el-dialog v-model="pendingOpen" title="待登记池 · 按手术日期" width="min(560px, 94vw)"><p class="note">所选范围内已保存到 NAS 的待登记记录，点击日期继续登记。</p><div class="table-scroll"><table><thead><tr><th>手术日期</th><th>待登记</th><th>已登记待更新</th></tr></thead><tbody><tr v-for="d in data.pending_days" :key="d.date"><td><button class="text-link" @click="router.push({name:'schedule',query:{date:d.date}})">{{ d.date }} →</button></td><td>{{ d.pending }}</td><td>{{ d.updates }}</td></tr><tr v-if="!data.pending_days.length"><td colspan="3" class="empty">当前日期范围内没有待登记记录</td></tr></tbody></table></div></el-dialog>
    </template>
  </div>
</template>

<style scoped>
.dashboard { --edge:#e5e9ef; }
.scope-bar,.date-controls,.presets { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }.scope-bar { justify-content:space-between; background:#fff; border:1px solid var(--edge); padding:12px 16px; border-radius:12px; }.date-controls { font-size:13px; color:var(--graphite); }.date-controls :deep(.el-date-editor) { width:255px; flex:0 1 255px; }
.presets button { border:0; border-radius:6px; background:transparent; font:inherit; font-size:13px; padding:7px 10px; cursor:pointer; color:var(--graphite); }.presets button.on { background:#edf3ff; color:var(--primary); font-weight:600; }.scope-caption { font-size:12px; color:var(--graphite); margin:12px 2px; line-height:1.7; }.error { margin-top:12px; }.initial-loading { padding:60px; text-align:center; color:var(--graphite); }
.metrics { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:12px; margin-bottom:14px; }.metric { text-align:left; font:inherit; background:#fff; border:1px solid var(--edge); border-radius:12px; padding:15px 16px; min-width:0; color:var(--ink); }button.metric { cursor:pointer; }button.metric:hover { border-color:var(--primary); }.metric>span { font-size:13px; color:var(--graphite); }.metric strong { display:block; font-size:30px; line-height:1.5; font-weight:650; font-variant-numeric:tabular-nums; white-space:nowrap; }.metric strong small { font-size:12px; color:var(--graphite); font-weight:400; margin-left:5px; }.metric em { display:block; font-style:normal; font-size:11.5px; line-height:1.6; color:var(--graphite); }.green { color:#2f7d52; }.amber { color:#9b660a; }
.panel-grid { display:grid; gap:14px; margin-bottom:14px; }.main-grid { grid-template-columns:minmax(0,1.6fr) minmax(0,1fr); }.distributions { grid-template-columns:repeat(3,minmax(0,1fr)); }.panel { background:#fff; border:1px solid var(--edge); border-radius:12px; padding:18px 20px; min-width:0; }.panel-head { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; margin-bottom:16px; }.panel-head h2 { font-size:15px; font-weight:650; margin:0; }.panel-head>span { font-size:11.5px; color:var(--graphite); }.summary-line { display:flex; gap:22px; flex-wrap:wrap; color:var(--graphite); font-size:12px; }.summary-line b { font-size:17px; color:var(--ink); margin:0 4px; font-variant-numeric:tabular-nums; }.chart { height:228px; margin-top:8px; }.note { font-size:11.5px; line-height:1.7; color:var(--graphite); margin:12px 0 0; }
.completion { display:flex; justify-content:space-between; gap:8px; font-size:13px; }.completion b { color:#2f7d52; }.progress { height:7px; border-radius:10px; overflow:hidden; background:#edf1f5; margin:10px 0 16px; }.progress i { display:block; height:100%; background:#2f7d52; border-radius:inherit; }.issue-grid { display:grid; grid-template-columns:1fr 1fr; gap:8px; }.issue-grid button { background:#f7f9fc; border:0; padding:12px; border-radius:8px; text-align:left; cursor:pointer; font:inherit; }.issue-grid span { font-size:12px; color:var(--graphite); display:block; }.issue-grid b { font-size:25px; font-variant-numeric:tabular-nums; }.issue-grid small { font-size:13px; font-weight:400; }.text-link { background:none; border:0; color:var(--primary); padding:0; font:inherit; font-size:12px; cursor:pointer; }.text-link:hover { text-decoration:underline; }details { margin-top:12px; font-size:12px; }summary { cursor:pointer; color:var(--graphite); }.field-tags { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }.field-tags span { background:#f7f9fc; padding:3px 6px; border-radius:4px; }
.sex-row { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:15px; padding-bottom:12px; border-bottom:1px solid var(--edge); }.sex-row span { font-size:12px; }.sex-row b { margin:0 5px; }.sex-row small { color:var(--graphite); }.table-scroll { overflow:auto; }table { width:100%; border-collapse:collapse; font-size:12px; font-variant-numeric:tabular-nums; }th,td { padding:9px 10px; text-align:right; border-bottom:1px solid #eef1f5; white-space:nowrap; }th { background:#f7f9fc; font-weight:500; color:var(--graphite); position:sticky; top:0; z-index:1; }th:first-child,td:first-child { text-align:left; }.doctor-table { max-height:305px; }.room-bars { max-height:305px; overflow:auto; }.weekly-panel { margin-bottom:14px; }.weekly-table { max-height:280px; }.partial { display:block; font-size:10px; color:var(--graphite); }.short { background:#fff7e7; color:#8b5b07; }.count-link { border:0; background:none; font:inherit; color:inherit; cursor:pointer; min-width:28px; }.count-link:hover { color:var(--primary); text-decoration:underline; }.empty { text-align:center!important; color:var(--graphite); padding:22px; }
.media-stats { display:grid; grid-template-columns:1fr 1fr; gap:15px; }.media-stats>div:last-child { grid-column:1/-1; }.media-stats span,.media-stats em { display:block; font-size:12px; color:var(--graphite); font-style:normal; }.media-stats b { font-size:24px; line-height:1.7; font-variant-numeric:tabular-nums; }.media-stats small { font-size:12px; font-weight:400; }.disk { border-top:1px solid var(--edge); padding-top:14px; margin-top:16px; }.disk-progress i { background:#7895bd; }.disk-numbers { display:flex; justify-content:space-between; font-size:12px; gap:10px; flex-wrap:wrap; }.disk .note { margin-top:8px; }
@media(max-width:1350px) { .metrics { grid-template-columns:repeat(3,minmax(0,1fr)); }.distributions { grid-template-columns:1fr 1fr; }.distributions .panel:last-child { grid-column:1/-1; }.distributions .panel:last-child :deep(.stat-bars) { grid-template-columns:1fr 1fr; column-gap:26px; } }
@media(max-width:1000px) { .main-grid { grid-template-columns:1fr; }.scope-bar { gap:12px; }.panel { padding:16px; } }
@media(max-width:650px) { .metrics { grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }.metric { padding:12px; }.metric strong { font-size:26px; }.distributions { grid-template-columns:1fr; }.distributions .panel:last-child :deep(.stat-bars) { grid-template-columns:1fr; }.date-controls { width:100%; }.date-controls>span { display:none; }.scope-bar { padding:10px; }.presets { gap:2px; }.presets button { padding:6px 8px; }.summary-line { gap:10px; }.panel-head { gap:8px; } }
</style>
