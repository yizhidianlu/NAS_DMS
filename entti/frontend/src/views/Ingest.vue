<script setup>
import { onBeforeUnmount, onMounted, ref, toRefs } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmtBytes, fmtDuration, qs, session, today } from '../api.js'
import { confirmAction, toast, toastErr } from '../toast.js'
import { createBinding } from '../ingestBinding.js'

const router = useRouter()

const formFile = ref(null)
const formImporting = ref(false)
const formImportResult = ref(null)
async function importCompletedForms(ev) {
  const file = ev.target.files?.[0]
  if (!file) return
  formImporting.value = true
  formImportResult.value = null
  try {
    formImportResult.value = await api.postFile('/portal/import', file)
    const r = formImportResult.value
    toast(`导入 ${r.imported} 例，重复 ${r.duplicates} 例` + (r.errors.length ? `，${r.errors.length} 例需处理` : ''), r.errors.length ? 'warn' : 'ok')
  } catch (e) { toastErr(e) }
  finally { formImporting.value = false; ev.target.value = '' }
}

const files = ref([])
const inboxDir = ref('')
const loading = ref(false)
const binding = createBinding(api, today())
const { file: selected, preview, candidates, query: search, date: bindingDate,
  searching, binding: bindingBusy, page: candidatePage, total: candidateTotal } = toRefs(binding.state)
const duplicates = ref([])
const ingesting = ref(false)
const deleting = ref('')
let inboxRequest = 0

async function removeFile(row) {
  if (deleting.value || ingesting.value) return
  deleting.value = row.rel_path
  try {
    if (!await confirmAction(`删除「${row.rel_path}」？文件将移入收件箱隐藏回收目录，可由管理员恢复。`, '删除待入库文件')) return
    await api.del(`/inbox${qs({ rel_path: row.rel_path })}`)
    ++inboxRequest // 使此前仍在进行的扫描失效
    files.value = files.value.filter(f => f.rel_path !== row.rel_path)
    if (selected.value?.rel_path === row.rel_path) {
      binding.clear()
    }
    toast('已移入收件箱回收目录')
    await loadInbox()
  } catch (e) { toastErr(e) }
  finally { deleting.value = '' }
}

async function loadInbox() {
  const request = ++inboxRequest
  loading.value = true
  try {
    const r = await api.get('/inbox')
    if (request !== inboxRequest) return
    files.value = r.items
    inboxDir.value = r.dir
  } catch (e) {
    toastErr(e)
  } finally {
    if (request === inboxRequest) loading.value = false
  }
}

async function pick(f) {
  if (deleting.value || ingesting.value) return
  try { await binding.pick(f) } catch (e) { toastErr(e) }
}

async function doSearch(page = 1) {
  if (ingesting.value) return
  try { await binding.search(typeof page === 'number' ? page : 1) } catch (e) { toastErr(e) }
}

async function bind(c) {
  try {
    await binding.bind(c)
  } catch (e) {
    toastErr(e)
  }
}

async function confirmIngest() {
  if (deleting.value || ingesting.value || !selected.value || !preview.value) return
  const body = binding.payload()
  if (!body) { binding.invalidate(); return }
  ingesting.value = true
  try {
    const r = await api.post('/inbox/ingest', body)
    toast(`已归档为 ${r.final_name}`)
    if (r.renamed?.length) toast(`原有 ${r.renamed.length} 个同类文件已重新编号`, 'warn')
    binding.clear()
    await loadInbox()
  } catch (e) {
    toastErr(e)
  } finally {
    ingesting.value = false
  }
}


/* —— 网页直传 ——
 * 请求体直接就是文件本身（不是 multipart），后端边收边写盘。
 * 用 XHR 而不是 fetch：fetch 拿不到上传进度。
 * 操作人姓名是中文，HTTP 头只能是 ASCII，必须 encodeURIComponent。 */
const MAX_BYTES = 8 * 1024 * 1024 * 1024
const VIDEO_EXT = ['.mp4', '.m4v', '.mov', '.avi', '.mkv', '.mts', '.m2ts', '.ts',
                   '.wmv', '.webm', '.mpg', '.mpeg']
const IMAGE_EXT = ['.jpg', '.jpeg', '.png', '.webp', '.bmp']
const IMAGE_MAX_BYTES = 32 * 1024 * 1024
const uploadRef = ref(null)
const active = ref(0)

function beforeUpload(file) {
  const ext = (file.name.match(/\.[^.]+$/) || [''])[0].toLowerCase()
  if (![...VIDEO_EXT, ...IMAGE_EXT].includes(ext)) {
    toast(`「${file.name}」格式不支持，请选择视频或 JPG、PNG、WebP、BMP 图片`, 'warn')
    return false
  }
  const isImage = IMAGE_EXT.includes(ext)
  if (file.size > (isImage ? IMAGE_MAX_BYTES : MAX_BYTES)) {
    toast(`「${file.name}」超过 ${isImage ? '32 MB' : '8 GB'} 上限，已跳过`, 'warn')
    return false
  }
  return true
}

function sendFile(opt) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `/api/inbox/upload?filename=${encodeURIComponent(opt.file.name)}`)
    if (session.operator) xhr.setRequestHeader('X-Operator', encodeURIComponent(session.operator))
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) opt.onProgress({ percent: (e.loaded / e.total) * 100 })
    }
    xhr.onload = () => {
      let body = null
      try { body = JSON.parse(xhr.responseText) } catch { /* 非 JSON 响应 */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body)
      else {
        const d = body?.detail
        const error = new Error(typeof d === 'string' ? d : `上传失败（${xhr.status}）`)
        const caseId = Number(xhr.getResponseHeader('X-ENTTI-Duplicate-Case'))
        const mediaId = Number(xhr.getResponseHeader('X-ENTTI-Duplicate-Media'))
        if (xhr.status === 409 && caseId > 0 && mediaId > 0) error.duplicate = {
          caseId, mediaId, date: xhr.getResponseHeader('X-ENTTI-Duplicate-Date'), name: opt.file.name,
        }
        reject(error)
      }
    }
    xhr.onerror = () => reject(new Error('网络中断，上传失败，请重试'))
    active.value += 1
    xhr.onloadend = () => { active.value = Math.max(0, active.value - 1) }
    xhr.send(opt.file)
  })
}

function onUploaded(res, file) {
  toast(res?.renamed
    ? `「${file.name}」已上传（收件箱里已有同名文件，存为 ${res.name}）`
    : `「${file.name}」已上传`)
  loadInbox()
}

function onUploadError(err, file) {
  if (err?.duplicate) {
    duplicates.value = [...duplicates.value.filter(d => d.mediaId !== err.duplicate.mediaId), err.duplicate]
  }
  toast(`「${file.name}」${err?.message || '上传失败'}`, 'late')
}

function clearFinished() {
  uploadRef.value?.clearFiles(['success', 'fail'])
}

/* 还有文件在传时离开页面，浏览器会先确认——半途而废的上传得重来 */
function guardLeave(e) {
  if (active.value > 0) { e.preventDefault(); e.returnValue = '' }
}

onMounted(() => {
  loadInbox()
  window.addEventListener('beforeunload', guardLeave)
})
onBeforeUnmount(() => { binding.invalidate(); window.removeEventListener('beforeunload', guardLeave) })
</script>

<template>
  <div class="page-head">
    <div>
      <h1>数据入库</h1>
      <p class="sub">
        把视频或图片拖进下方上传区，再绑定到病例。系统负责改名、校验与归档。
      </p>
    </div>
      <el-space>
        <el-button type="primary" :loading="formImporting" @click="formFile?.click()">导入已填表单</el-button>
        <input ref="formFile" type="file" accept=".json,.entti.json" hidden @change="importCompletedForms" />
        <el-button :loading="loading" @click="loadInbox">重新扫描</el-button>
      </el-space>
  </div>

    <el-alert v-if="formImportResult" :type="formImportResult.errors.length ? 'warning' : 'success'" :closable="true" class="mb" @close="formImportResult = null">
      <template #title>表单导入：成功 {{ formImportResult.imported }} 例，重复跳过 {{ formImportResult.duplicates }} 例</template>
      <p>导入只更新对应病例的表单，评分由 NAS 重新计算。视频和图片继续在下方入库。</p>
      <p v-for="e in formImportResult.errors" :key="e.row">第 {{ e.row }} 例：{{ e.message }}</p>
      <p v-for="item in formImportResult.items.filter(i => i.missing)" :key="item.row">{{ item.name }}：草稿已保存，还有 {{ item.missing }} 处待填。</p>
    </el-alert>

  <el-card shadow="never" class="upload-card">
    <template #header>
      <div class="up-head">
        <span>上传视频或图片</span>
        <span class="up-meta">
          <template v-if="active">正在上传 {{ active }} 个文件，请勿关闭页面</template>
          <el-button v-else size="small" text @click="clearFinished">清空已完成</el-button>
        </span>
      </div>
    </template>
    <el-upload
      ref="uploadRef"
      drag
      multiple
      :http-request="sendFile"
      :before-upload="beforeUpload"
      :on-success="onUploaded"
      :on-error="onUploadError"
      :accept="[...VIDEO_EXT, ...IMAGE_EXT].join(',')"
    >
      <div class="drop">
        <b>把视频或图片拖到这里</b>
        <span>或点击选择文件，可一次选多个 · 视频 ≤ 8 GB · 图片 ≤ 32 MB</span>
        <span>图片支持 JPG、PNG、WebP、BMP，最多 4000 万像素；图片作为附件，不替代视频采集。</span>
      </div>
      <template #tip>
        <div class="up-tip">
          传完的文件会出现在下方收件箱里，再逐个绑定到病例即可。
          网段相通的电脑也可以继续用共享目录
          <code class="mono">\\172.18.208.12\ENT-TI\inbox</code>（在文件资源管理器里打开，不是浏览器）。
        </div>
      </template>
    </el-upload>
  </el-card>

  <el-alert v-for="d in duplicates" :key="d.mediaId" type="warning" class="mb" closable
            @close="duplicates = duplicates.filter(item => item.mediaId !== d.mediaId)">
    <template #title>「{{ d.name }}」已绑定到 {{ d.date }} 的手术病例</template>
    <p>如日期绑错，打开原病例，在该文件下点击「删除此视频 / 删除此图片」，再重新上传并选择正确手术日期。不要删除整个病例。</p>
    <el-button tag="a" target="_blank" :href="router.resolve({ name: 'case', params: { id: d.caseId } }).href">
      打开已入库病例，处理该文件
    </el-button>
  </el-alert>

  <el-row :gutter="14" style="margin-bottom: 14px">
    <el-col :span="6">
      <el-card shadow="never" class="tile">
        <div class="k">待入库</div>
        <div class="v">{{ files.length }}</div>
      </el-card>
    </el-col>
  </el-row>

  <el-row :gutter="14">
    <el-col :xs="24" :lg="16">
      <el-card shadow="never">
        <template #header>
          <div class="up-head">
            <span>收件箱</span>
            <span class="muted tiny">选择文件并绑定病例后入库</span>
          </div>
        </template>
        <el-table v-loading="loading" :data="files" style="width: 100%" highlight-current-row
                  @row-click="pick">
          <template #empty>
            <el-empty description="收件箱是空的。上传视频或图片，或拷进共享目录后点「重新扫描」" />
          </template>
          <el-table-column label="文件" min-width="240">
            <template #default="{ row }">
              <div class="mono fname">{{ row.rel_path }}</div>
              <div class="muted tiny">{{ row.modified_at.replace('T', ' ') }}</div>
            </template>
          </el-table-column>
          <el-table-column label="参数" min-width="200">
            <template #default="{ row }">
              <span v-if="row.meta?.available" class="tiny">
                {{ row.media_type === 'image' ? '图片' : '视频' }} · {{ row.meta.width }}×{{ row.meta.height }} ·
                <template v-if="row.media_type !== 'image'">
                  {{ row.meta.fps ? row.meta.fps.toFixed(0) : '—' }}fps · {{ fmtDuration(row.meta.duration) }} ·
                </template>
                {{ row.meta.codec }}
              </span>
              <span v-else class="muted tiny">未能读取</span>
            </template>
          </el-table-column>
          <el-table-column label="大小" width="100" align="right" class-name="mono">
            <template #default="{ row }">{{ fmtBytes(row.size) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="150" align="right" fixed="right">
            <template #default="{ row }">
              <el-button size="small" :disabled="!!deleting || ingesting" @click.stop="pick(row)">绑定</el-button>
              <el-button size="small" type="danger" plain :loading="deleting === row.rel_path"
                         :disabled="ingesting || (!!deleting && deleting !== row.rel_path)"
                         @click.stop="removeFile(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-card>
    </el-col>

    <el-col :xs="24" :lg="8">
      <el-card shadow="never" class="side">
        <template #header>
          {{ !selected ? '绑定病例' : !preview ? '为这个文件选择病例' : '确认归档' }}
        </template>

        <el-empty v-if="!selected" description="先在左侧选一个文件" :image-size="70" />

        <template v-else-if="!preview">
          <p class="mono fname small">{{ selected.rel_path }}</p>
          <el-alert v-if="selected.media_type === 'image' && selected.qc_flags?.length" type="error" :closable="false" class="mb">
            <template #title>图片无法读取</template>
            <ul class="flags">
              <li v-for="(fl, i) in selected.qc_flags" :key="i">{{ fl.message }}</li>
            </ul>
            <div class="tiny">请更换可读取的图片后再入库。</div>
          </el-alert>

          <label class="date-label">本次手术日期</label>
          <el-date-picker v-model="bindingDate" type="date" value-format="YYYY-MM-DD" format="YYYY-MM-DD"
                          :clearable="false" class="mb binding-date" @change="doSearch()" />
          <p class="tiny muted">只查找所选日期的病例。同一患者再次手术，请选择本次日期；不会自动改用历史病例。</p>
          <el-input v-model="search" placeholder="姓名 / 拼音 / 住院号" clearable class="mb" @input="binding.invalidate"
                    @keyup.enter="doSearch">
            <template #append><el-button @click="doSearch">查找</el-button></template>
          </el-input>

          <el-empty v-if="!candidates.length && !searching"
                    description="所选日期没有匹配病例，请核对日期或到「术前登记」建档" :image-size="60" />
          <div v-loading="searching" class="cands">
            <template v-for="c in candidates" :key="c.id">
              <button class="cand" type="button" :disabled="bindingBusy || searching" @click="bind(c)">
                <b>{{ c.name }}</b>
                <strong class="case-date">手术日期：{{ c.surgery_date }} · {{ c.room || '术间未填' }}</strong>
                <span v-if="c.hospital_id" class="mono tiny raw-id">{{ c.hospital_id }} · {{ c.surgery_date }}</span>
                <span v-else class="tiny">
                  <span class="nohid">住院号待补</span> · <span class="mono">{{ c.surgery_date }}</span>
                </span>
                <span class="tiny muted">
                  {{ c.surgery_name || '未填术式' }} · {{ c.video_count }} 段视频 / {{ c.image_count || 0 }} 张图片
                </span>
              </button>
              <!-- 新标签页打开：本页可能还有文件在上传，不能跳走 -->
              <a v-if="!c.hospital_id" class="fill tiny" target="_blank"
                 :href="router.resolve({ name: 'case', params: { id: c.id } }).href">
                在新标签页打开「{{ c.name }}」的表单补填住院号，保存后回来点上面的卡片
              </a>
            </template>
          </div>
          <el-pagination v-if="candidateTotal > 50" small layout="prev, pager, next"
                         :current-page="candidatePage" :page-size="50" :total="candidateTotal" @current-change="doSearch" />
        </template>

        <template v-else>
          <el-descriptions :column="1" size="small" border>
            <el-descriptions-item label="手术日期"><strong class="case-date">{{ preview.case.surgery_date }}</strong></el-descriptions-item>
            <el-descriptions-item label="病例">{{ preview.case_label }}</el-descriptions-item>
            <el-descriptions-item label="手术名称">{{ preview.case.surgery_name || '未填' }}</el-descriptions-item>
            <el-descriptions-item label="本次文件"><span class="fname">{{ selected.rel_path }}</span></el-descriptions-item>
          </el-descriptions>

          <div class="newname mono">{{ preview.new_name }}</div>
          <el-alert v-if="preview.media_type === 'image' && preview.meta?.suffix_mismatch"
                    type="info" :closable="false" class="mb"
                    :title="`已识别实际图片格式 ${preview.meta.codec.toUpperCase()}，归档使用 ${preview.meta.actual_suffix} 后缀，原图内容保持不变。`" />

          <el-alert v-if="preview.renames.length" type="warning" :closable="false" class="mb">
            <template #title>{{ preview.media_type === 'image' ? '该病例将有多张图片' : '该病例将变为多段视频' }}</template>
            <div class="tiny">
              按命名规则，已归档的同类文件需要更新编号（图片和视频分别编号）：
            </div>
            <ul class="flags mono">
              <li v-for="r in preview.renames" :key="r.video_id">{{ r.from }} → {{ r.to }}</li>
            </ul>
          </el-alert>

          <el-alert v-if="preview.duplicate_of" type="error" :closable="false" class="mb">
            <template #title>内容重复，无法入库</template>
            <div class="tiny">
              该文件与已入库的 <span class="mono">{{ preview.duplicate_of.final_name }}</span>
              内容完全相同（SHA-256 一致）。
            </div>
            <el-button tag="a" target="_blank" :href="router.resolve({ name: 'case', params: { id: preview.duplicate_of.case_id } }).href">
              打开原病例，单独删除误绑文件
            </el-button>
          </el-alert>

          <div class="hashline">
            <span class="muted tiny">校验值</span>
            <span class="mono tiny hash">{{ preview.sha256 }}</span>
          </div>

          <div class="acts">
            <el-button :disabled="ingesting" @click="doSearch()">重选</el-button>
            <el-button type="primary" :loading="ingesting" :disabled="!!preview.duplicate_of || !!deleting"
                       @click="confirmIngest">
              确认归档
            </el-button>
          </div>
        </template>
      </el-card>
    </el-col>
  </el-row>
</template>

<style scoped>
.upload-card { margin-bottom: 14px; }
.date-label { display: block; font-weight: 600; margin-bottom: 6px; }
.binding-date { max-width: 100%; }
.case-date { color: var(--el-color-primary); font-size: 15px; }
.up-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.up-meta { font-size: 12.5px; font-weight: 500; color: var(--el-color-warning); }
.drop { display: flex; flex-direction: column; gap: 4px; padding: 6px 0; }
.drop b { font-size: 15px; font-weight: 600; color: var(--ink); }
.drop span { font-size: 12.5px; color: var(--graphite); }
.up-tip { margin-top: 8px; font-size: 12px; color: var(--graphite); line-height: 1.6; }
.up-tip code { background: var(--fog); border-radius: var(--r-sm); padding: 0 5px; }
:deep(.el-upload), :deep(.el-upload-dragger) { width: 100%; }
:deep(.el-upload-dragger) { padding: 22px 16px; border-radius: var(--r-lg); }
.tile .k { font-size: 12px; color: var(--graphite); font-weight: 600; }
.tile .v { font-size: 26px; font-weight: 600; font-variant-numeric: tabular-nums; margin-top: 2px; }
.tile .v.bad { color: var(--el-color-danger); }
.side { position: sticky; top: 16px; }
.small { font-size: 12.5px; }
.tiny { font-size: 11.5px; line-height: 1.55; }
.fname { word-break: break-all; font-size: 12px; }
.mb { margin-bottom: 10px; }
.flags { margin: 5px 0 0; padding-left: 16px; font-size: 11.5px; }
.cands { display: flex; flex-direction: column; gap: 6px; max-height: 420px; overflow-y: auto; }
.cand {
  display: flex; flex-direction: column; gap: 2px;
  width: 100%; text-align: left; font: inherit;
  border: 1px solid var(--hairline); border-radius: var(--r-lg);
  background: var(--paper); padding: 9px 11px; cursor: pointer;
}
.cand:hover { border-color: var(--el-color-primary); background: var(--el-color-primary-light-9); }
.cand b { font-size: 13.5px; }
.nohid { color: var(--el-color-warning); font-weight: 600; }
.fill { margin: -2px 4px 4px; color: var(--el-color-primary); text-decoration: none; }
.fill:hover { text-decoration: underline; }
.newname {
  margin: 12px 0; font-size: 13px; font-weight: 600;
  background: var(--el-color-success-light-9); color: var(--el-color-success);
  border: 1px solid var(--el-color-success-light-5); border-radius: var(--r-md);
  padding: 10px 12px; word-break: break-all;
}
.hashline { display: flex; flex-direction: column; gap: 2px; margin-bottom: 12px; }
.hash { word-break: break-all; color: var(--graphite); }
.acts { display: flex; justify-content: flex-end; gap: 8px; }
</style>
