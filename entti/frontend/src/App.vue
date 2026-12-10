<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Search as SearchIcon, WarningFilled } from '@element-plus/icons-vue'
import { api, session, setOperator } from './api.js'
import { toast } from './toast.js'

const route = useRoute()
const router = useRouter()

const NAV = [
  { name: 'dashboard', label: '统计面板', icon: '▦' },
  { name: 'schedule', label: '术前登记', icon: '▤' },
  { name: 'ingest', label: '数据入库', icon: '▶' },
  { name: 'missing', label: '缺项漏项', iconComponent: WarningFilled },
  { name: 'search', label: '数据检索', iconComponent: SearchIcon },
]

const people = ref([])
const picking = ref(false)
const newName = ref('')
const health = ref(null)

const operatorInitial = computed(() => (session.operator || '?').slice(0, 1))

async function loadPeople() {
  try {
    const dicts = await api.get('/dicts?type=person')
    people.value = dicts.person || []
  } catch {
    people.value = []
  }
}

async function choose(name) {
  setOperator(name)
  picking.value = false
}

async function addPerson() {
  const name = newName.value.trim()
  if (!name) return
  await api.post('/dicts', { type: 'person', key: name, value: name })
  newName.value = ''
  await loadPeople()
  choose(name)
  toast(`已添加 ${name}`)
}

onMounted(async () => {
  await loadPeople()
  try {
    health.value = await api.get('/health')
  } catch {
    health.value = null
  }
  if (!session.operator) picking.value = true
})
</script>

<template>
  <div class="app">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">ENT</span>
        <span>气管插管数据管理</span>
      </div>

      <nav class="steps" aria-label="主导航">
        <button
          v-for="item in NAV"
          :key="item.name"
          class="nav-btn"
          :class="{ active: route.name === item.name }"
          :title="item.label"
          :aria-label="item.label"
          type="button"
          @click="router.push({ name: item.name })"
        >
          <span class="nav-icon" aria-hidden="true">
            <component :is="item.iconComponent" v-if="item.iconComponent" />
            <template v-else>{{ item.icon }}</template>
          </span>
          <span class="nav-label">{{ item.label }}</span>
        </button>
      </nav>

      <div class="side-foot">
        <div v-if="health" class="side-note">
          v{{ health.version }} · 表单 {{ health.form_version }}
          <span v-if="!health.media_tools.ffprobe" class="side-warn">· ffprobe 未安装</span>
        </div>
        <button class="operator" type="button" :title="session.operator || '选择当前操作人'" :aria-label="'当前操作人：' + (session.operator || '未选择')" @click="picking = !picking">
          <span class="avatar">{{ operatorInitial }}</span>
          <span class="who">
            <b>{{ session.operator || '未选择操作人' }}</b>
            <i>当前操作人</i>
          </span>
        </button>
        <div v-if="picking" class="picker">
          <p class="picker-hint">
            一期不做登录。选定后，你的每一次录入、入库、删除都会连同姓名记入日志。
          </p>
          <button
            v-for="p in people"
            :key="p.key"
            class="picker-item"
            type="button"
            @click="choose(p.value)"
          >
            {{ p.value }}
          </button>
          <div class="picker-add">
            <el-input v-model="newName" size="small" placeholder="新增姓名"
                      @keyup.enter="addPerson" />
            <el-button size="small" type="primary" @click="addPerson">添加</el-button>
          </div>
        </div>
      </div>
    </aside>

    <main class="main">
      <router-view v-if="session.operator" :key="$route.path" />
      <el-card v-else shadow="never" class="gate">
        <el-empty description="请先在左下角选择当前操作人">
          <p class="gate-note">
            系统不设账号密码，靠「当前操作人」把每一次修改追溯到人。选定后即可开始录入。
          </p>
        </el-empty>
      </el-card>
    </main>

  </div>
</template>

<style scoped>
.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: var(--r-lg);
  background: var(--primary);
  color: var(--on-primary);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
  flex: none;
}
.steps {
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.nav-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 16px;
  width: 16px;
  height: 16px;
  line-height: 1;
  opacity: 0.85;
  font-size: 13px;
}
.nav-icon :deep(svg) {
  display: block;
  width: 14px;
  height: 14px;
}
.side-foot {
  position: relative;
  flex-shrink: 0;
  margin-top: auto;
  padding-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.side-note {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
  padding: 0 6px;
}
.side-warn {
  color: var(--warn-border);
}
.operator {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 10px;
  border: 0;
  border-radius: var(--r-lg);
  background: rgba(255, 255, 255, 0.08);
  color: var(--on-ink);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.operator:hover {
  background: rgba(255, 255, 255, 0.14);
}
.avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: var(--pill);
  background: var(--primary);
  font-size: 13px;
  font-weight: 700;
  flex: none;
}
.who {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.who b {
  font-size: 13.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.who i {
  font-style: normal;
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.picker {
  position: absolute;
  bottom: calc(100% + 8px);
  left: 0;
  right: 0;
  z-index: 20;
  background: var(--ink);
  border-radius: var(--r-lg);
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 3px;
  max-height: min(320px, calc(100dvh - 150px));
  overflow-y: auto;
}
.picker-hint {
  margin: 0 0 6px;
  font-size: 11.5px;
  line-height: 1.5;
  color: rgba(255, 255, 255, 0.55);
}
.picker-item {
  border: 0;
  background: transparent;
  color: var(--on-ink);
  font: inherit;
  font-size: 13.5px;
  text-align: left;
  padding: 7px 9px;
  border-radius: var(--r-md);
  cursor: pointer;
}
.picker-item:hover {
  background: rgba(255, 255, 255, 0.12);
}
.picker-add {
  display: flex;
  gap: 6px;
  margin-top: 6px;
}
.picker-add :deep(.el-input__wrapper) {
  background: rgba(0, 0, 0, 0.25);
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.2) inset;
}
.picker-add :deep(.el-input__inner) { color: var(--on-ink); }
.gate { max-width: 560px; }
.gate-note {
  margin: 0;
  color: var(--graphite);
  font-size: 13px;
  line-height: 1.6;
  max-width: 42ch;
}
/* Narrow screens keep navigation and the operator pinned without squeezing content. */
@media (max-width: 900px) {
  .sidebar { width: 72px; flex-basis: 72px; padding: 12px 8px; overflow: visible; z-index: 10; }
  .brand { justify-content: center; padding: 8px 0 18px; }
  .brand > span:last-child, .nav-label, .who, .side-note { display: none; }
  .nav-btn { justify-content: center; min-height: 44px; padding: 12px; }
  .operator { justify-content: center; padding: 10px 0; }
  .picker { width: 250px; right: auto; }
  .main { padding: 20px 16px; }
}
@media (max-width: 600px) {
  .sidebar { width: 56px; flex-basis: 56px; padding: 10px 4px; }
  .main { padding: 18px 12px; }
}
</style>
