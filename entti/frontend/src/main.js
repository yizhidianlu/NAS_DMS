import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'

import App from './App.vue'

// 顺序要紧：Element Plus 自带样式在前，主题覆盖在后，否则覆盖不生效
import 'element-plus/dist/index.css'
import './styles/tokens.css'
import './styles/element-theme.css'
import './styles/app.css'

const routes = [
  { path: '/', redirect: { name: 'dashboard' } },
  { path: '/dashboard', name: 'dashboard', component: () => import('./views/Dashboard.vue') },
  { path: '/schedule', name: 'schedule', component: () => import('./views/Schedule.vue') },
  { path: '/ingest', name: 'ingest', component: () => import('./views/Ingest.vue') },
  { path: '/missing', name: 'missing', component: () => import('./views/Missing.vue') },
  { path: '/review', redirect: { name: 'missing' } }, // 审核页已取消，旧书签跳到缺项漏项
  { path: '/search', name: 'search', component: () => import('./views/Search.vue') },
  { path: '/case/:id', name: 'case', component: () => import('./views/CaseForm.vue'), props: true },
]

const router = createRouter({ history: createWebHashHistory(), routes })

createApp(App).use(router).use(ElementPlus, { locale: zhCn }).mount('#app')
