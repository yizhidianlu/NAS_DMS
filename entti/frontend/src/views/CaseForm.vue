<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api, deleteCase, fmtBytes, fmtDuration } from '../api.js'
import { confirmAction, toast, toastErr } from '../toast.js'
import FormRenderer from '../components/FormRenderer.vue'
import { mediaSource, mediaKey } from '../mediaSource.js'

const props = defineProps({ id: { type: String, required: true } })
const router = useRouter()

const schema = ref(null)
const caseData = ref(null)
const answers = ref({})
const errors = ref([])
const scores = ref({})
const collapsed = ref({})
const saving = ref(false)
const dirty = ref(false)
const deletingMedia = ref(null)
const verifying = ref(null)
const mediaChecks = ref({})
const playbackErrors = ref({})
const previewName = ref('')
const previewError = ref('')

/* 没有审核环节了：保存即生效，是否齐全由后端随时判定（缺住院号 / 缺视频 / 表单缺项） */
const issues = computed(() => caseData.value?.issues || [])

let computeTimer = null
let disposed = false
onBeforeUnmount(() => { disposed = true; clearTimeout(computeTimer) })

async function load() {
  const [s, c] = await Promise.all([api.get('/form/schema'), api.get(`/cases/${props.id}`)])
  if (disposed) return
  schema.value = s
  caseData.value = c
  for (const sec of s.sections) if (sec.collapsed_by_default) collapsed.value[sec.id] = true

  answers.value = {
    name: c.name, name_pinyin: c.name_pinyin, hospital_id: c.hospital_id,
    surgery_date: c.surgery_date, surgery_name: c.surgery_name,
    room: c.room, anesthesiologist: c.anesthesiologist,
    ...(c.form || {}),
  }
  // 库里的住院号为准：它可能是建档后才从术前登记补进来的，表单里存的还是空的
  if (c.hospital_id) answers.value.hospital_id = c.hospital_id
  scores.value = c.scores || {}
  await recompute()
  dirty.value = false
}

async function recompute() {
  try {
    const r = await api.post('/form/compute', answers.value)
    if (disposed) return
    previewName.value = r.filename_preview || ''
    previewError.value = r.filename_preview_error || ''
    errors.value = r.errors
    scores.value = r.scores
  } catch (e) {
    toastErr(e)
  }
}

watch(
  answers,
  () => {
    dirty.value = true
    clearTimeout(computeTimer)
    computeTimer = setTimeout(recompute, 250) // 打字时别每个字符都发请求
  },
  { deep: true },
)

/* 总尝试次数 ↔ IDS N1 双向联动：填一个自动算另一个 */
watch(
  () => answers.value.attempts,
  (v) => {
    if (v == null || v === '') return
    const n1 = Math.max(0, Number(v) - 1)
    if (answers.value.ids_n1 !== n1) answers.value = { ...answers.value, ids_n1: n1 }
  },
)
watch(
  () => answers.value.ids_n1,
  (v) => {
    if (v == null || v === '') return
    const att = Number(v) + 1
    if (answers.value.attempts !== att) answers.value = { ...answers.value, attempts: att }
  },
)

async function save() {
  if (deletingMedia.value) return
  saving.value = true
  try {
    const r = await api.put(`/cases/${props.id}`, answers.value)
    caseData.value = r
    errors.value = r.errors || []
    scores.value = r.scores || {}
    dirty.value = false
    toast(
      errors.value.length ? `已保存，表单还有 ${errors.value.length} 处没填完` : '已保存',
      errors.value.length ? 'warn' : 'ok',
    )
  } catch (e) {
    toastErr(e)
  } finally {
    saving.value = false
  }
}

async function fixPinyin() {
  const r = await api.post('/pinyin', { name: answers.value.name })
  if (r.ok) {
    answers.value = { ...answers.value, name_pinyin: r.pinyin }
    toast(`已转写为 ${r.pinyin}`)
  } else {
    toast(r.message, 'warn')
  }
}

/* 日间病人登记时可以没有住院号，但文件名要用它——补齐之前视频入不了库 */
const missingHid = computed(() => !String(caseData.value?.hospital_id ?? '').trim())
const lockedKeys = computed(() => (caseData.value?.pinyin_locked ? ['name_pinyin', 'hospital_id'] : []))

async function removeCase() {
  if (deletingMedia.value || saving.value) return
  const c = caseData.value
  const vids = c.videos.length + (c.images?.length || 0)
  const ok = await confirmAction(
    `将删除病例「${c.name} · ${c.subject_code}」的表单；关联的术前登记信息会退回原日期待登记池，默认不勾选` +
      (vids ? `，${vids} 个视频/图片文件移入回收目录（不真删，管理员可找回）` : '') +
      '。此操作会以你的名字记入审计日志。',
    '删除病例',
  )
  if (!ok) return
  try {
    const result = await deleteCase(c.id)
    toast(result.returned_to_pool ? '病例已删除，术前登记信息已退回待登记池' : '病例已删除')
    router.push({ name: 'schedule' })
  } catch (e) {
    toastErr(e)
  }
}

async function removeMedia(item) {
  if (deletingMedia.value || saving.value) return
  deletingMedia.value = item.id
  const caseId = caseData.value.id
  try {
    const kind = item.media_type === 'image' ? '图片' : '视频'
    if (!await confirmAction(`仅删除 ${caseData.value.surgery_date}「${caseData.value.name}」的${kind}「${item.final_name}」？病例表单和其他文件保留；该文件移入回收目录。若绑定错误，删除后可重新上传到正确手术日期。`, `删除此${kind}`)) return
    await api.del(`/videos/${item.id}`)
    // Refresh the saved media/issue state only. Do not reload answers: the user
    // may have edits in the form that have not been saved yet.
    toast('该文件已移入回收目录；可重新上传并绑定到正确日期')
    try { caseData.value = await api.get(`/cases/${caseId}`) }
    catch (e) { toast('文件已删除，但列表刷新失败，请刷新页面核对', 'warn') }
  } catch (e) { toastErr(e) }
  finally { deletingMedia.value = null }
}

onMounted(load)

async function verifyMedia(item) {
  if (verifying.value) return
  verifying.value = item.id
  try {
    const result = await api.post(mediaSource(caseData.value.id, item, 'verify').replace(/^\/api/, ''))
    if (!disposed) mediaChecks.value[item.id] = result
  } catch (e) { if (!disposed) toastErr(e) }
  finally { verifying.value = null }
}
</script>

<template>
  <template v-if="schema && caseData">
    <div class="page-head">
      <div>
        <h1>
          {{ caseData.name }} ·
          <span v-if="caseData.hospital_id" class="raw-id">{{ caseData.hospital_id }}</span>
          <el-tag v-else type="warning" effect="light">住院号待补</el-tag>
        </h1>
        <p class="sub">
          {{ caseData.subject_code }} · {{ caseData.surgery_date }}
          <el-tag v-if="caseData.complete" type="success" size="small" effect="light">数据齐全</el-tag>
          <el-tag v-else type="warning" size="small" effect="light">
            {{ issues.map((i) => i.label).join('、') }}
          </el-tag>
        </p>
      </div>
      <el-space>
        <el-button @click="router.back()">返回</el-button>
        <el-button text type="danger" :disabled="!!deletingMedia || saving" @click="removeCase">删除病例</el-button>
        <el-button type="primary" :loading="saving" :disabled="!!deletingMedia" @click="save">保存</el-button>
      </el-space>
    </div>

    <el-alert v-if="missingHid" type="warning" :closable="false" class="mb"
              title="住院号待补：日间病人入院后，在下方「患者人口学资料」里填上住院号并保存。补齐之前，这一例的视频没法入库。" />

    <el-row :gutter="14">
      <el-col :xs="24" :lg="17">
        <FormRenderer
          v-model="answers" :schema="schema" :errors="errors" :scores="scores"
          :collapsed="collapsed" :locked="lockedKeys"
          @toggle-section="(id) => (collapsed[id] = !collapsed[id])"
        />
      </el-col>

      <el-col :xs="24" :lg="7">
        <div class="side">
          <el-card shadow="never">
            <template #header>姓名拼音</template>
            <p class="muted small">决定归档文件名，归档后锁定。多音字姓氏请核对。</p>
            <div class="row">
              <el-input v-model="answers.name_pinyin" class="mono"
                        :disabled="caseData.pinyin_locked" />
              <el-button :disabled="caseData.pinyin_locked" @click="fixPinyin">
                重新转写
              </el-button>
            </div>
            <el-alert v-if="caseData.pinyin_locked" type="info" :closable="false" class="mt"
                      title="修改姓名、住院号或手术日期，请到「术前登记 → 编辑」保存，归档文件会同步改名" />
            <div v-if="previewName" class="filename mono">{{ previewName }}</div>
            <div v-else class="filename pending">{{ previewError || '补填住院号后才能生成文件名' }}</div>
            <p v-if="previewName.includes('__id-')" class="small muted">住院号按原文保存，归档名使用可还原的安全编码。</p>
          </el-card>

          <el-card shadow="never">
            <template #header>视频 {{ caseData.videos.length }} 段</template>
            <el-empty v-if="!caseData.videos.length" :image-size="60"
                      description="还没有视频。到「数据入库」页绑定视频；图片附件不能代替视频" />
            <div v-for="v in caseData.videos" :key="mediaKey(caseData.id, v)" class="vid">
              <div class="mono vname">{{ v.final_name }}</div>
              <el-button size="small" type="danger" plain :loading="deletingMedia === v.id"
                         :disabled="saving || (!!deletingMedia && deletingMedia !== v.id)" @click="removeMedia(v)">删除此视频</el-button>
              <div class="vmeta">
                {{ v.width }}×{{ v.height }} · {{ v.fps ? v.fps.toFixed(0) : '—' }}fps ·
                {{ fmtDuration(v.duration) }} · {{ fmtBytes(v.size) }}
              </div>
              <video v-if="v.playable" :key="mediaKey(caseData.id, v)" class="player" controls preload="none"
                     :poster="v.has_thumbnail ? mediaSource(caseData.id, v, 'thumbnail') : undefined"
                     :src="mediaSource(caseData.id, v)" @error="playbackErrors[v.id] = true"></video>
              <p v-if="playbackErrors[v.id]" class="small">播放失败，请点击「核对原文件」查看文件是否与入库记录一致。</p>
              <el-button size="small" tag="a" :href="mediaSource(caseData.id, v)" class="mt">
                下载原文件
              </el-button>
              <el-button size="small" :loading="verifying === v.id" :disabled="!!verifying && verifying !== v.id" @click="verifyMedia(v)">核对原文件</el-button>
              <el-alert v-if="mediaChecks[v.id]" :type="mediaChecks[v.id].matches ? 'success' : 'error'" :closable="false" class="mt">
                <template #title>{{ mediaChecks[v.id].matches ? 'NAS 原文件与入库校验值一致' : 'NAS 文件内容与入库记录不一致，请联系管理员核查，暂勿删除原文件' }}</template>
                <p>记录时长 {{ fmtDuration(mediaChecks[v.id].recorded_duration) }}；原文件实测 {{ fmtDuration(mediaChecks[v.id].actual_duration) }}。</p>
              </el-alert>
            </div>
          </el-card>

          <el-card shadow="never">
            <template #header>图片附件 {{ caseData.images?.length || 0 }} 张</template>
            <el-empty v-if="!caseData.images?.length" :image-size="50"
                      description="可在「数据入库」页上传并绑定图片" />
            <div v-for="im in caseData.images" :key="mediaKey(caseData.id, im)" class="vid">
              <div class="mono vname">{{ im.final_name }}</div>
              <el-button size="small" type="danger" plain :loading="deletingMedia === im.id"
                         :disabled="saving || (!!deletingMedia && deletingMedia !== im.id)" @click="removeMedia(im)">删除此图片</el-button>
              <div class="vmeta">{{ im.width }}×{{ im.height }} · {{ fmtBytes(im.size) }}</div>
              <el-image class="case-image" :src="mediaSource(caseData.id, im, 'thumbnail')"
                        :preview-src-list="[mediaSource(caseData.id, im)]"
                        preview-teleported fit="contain" :alt="im.final_name" />
              <el-button size="small" tag="a" :href="mediaSource(caseData.id, im)" class="mt">下载原图</el-button>
            </div>
          </el-card>

          <el-card v-if="errors.length" shadow="never">
            <template #header>
              <span class="err-hd">表单还有 {{ errors.length }} 处没填完</span>
            </template>
            <ul class="errs">
              <li v-for="(e, i) in errors" :key="i"><b>{{ e.label || e.field }}</b>　{{ e.message }}</li>
            </ul>
          </el-card>
        </div>
      </el-col>
    </el-row>
  </template>

  <el-skeleton v-else :rows="8" animated />
</template>

<style scoped>
.mb { margin-bottom: 14px; }
.mt { margin-top: 8px; }
  .side { display: flex; flex-direction: column; gap: 14px; position: sticky; top: 16px;
          max-height: calc(100vh - 32px); overflow-y: auto; }
  .side > .el-card { flex-shrink: 0; }
.small { font-size: 12px; }
.row { display: flex; gap: 8px; margin-top: 8px; }
.filename {
  margin-top: 10px; font-size: 12px; background: var(--cloud);
  border-radius: var(--r-md); padding: 8px 10px;
  word-break: break-all; color: var(--charcoal);
}
.filename.pending { color: var(--el-color-warning); }
.vid { border-top: 1px solid var(--hairline); padding-top: 10px; margin-top: 10px; }
.vid:first-of-type { border-top: 0; padding-top: 0; margin-top: 0; }
.vname { font-size: 12px; word-break: break-all; }
.vmeta { font-size: 11.5px; color: var(--graphite); margin: 3px 0 5px; }
.flags { display: flex; flex-direction: column; gap: 4px; align-items: flex-start; }
.flag { max-width: 100%; white-space: normal; height: auto; padding: 4px 8px; line-height: 1.4; }
.player { width: 100%; border-radius: var(--r-lg); margin-top: 8px; background: var(--ink); }
.case-image { display: block; width: 100%; height: 180px; margin-top: 8px; border-radius: var(--r-lg); background: var(--cloud); }
.err-hd { color: var(--el-color-danger); }
.errs { margin: 0; padding-left: 18px; font-size: 12.5px; color: var(--el-color-danger); }
.errs li { margin-top: 4px; }
.errs i { display: block; font-style: normal; font-size: 11px; color: var(--graphite); }
</style>
