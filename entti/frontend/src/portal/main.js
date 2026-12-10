import { createApp } from 'vue'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import '../styles/tokens.css'
import '../styles/element-theme.css'
import Portal from './Portal.vue'
import './portal.css'
createApp(Portal).use(ElementPlus, { locale: zhCn }).mount('#app')
