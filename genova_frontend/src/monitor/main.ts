import { createApp } from 'vue'
import i18n, { setLanguage } from '@/i18n'
import '@fontsource-variable/inter'
import '@/assets/index.css'
import '@/assets/themes.css'
import MonitorApp from './MonitorApp.vue'

if (!localStorage.getItem('language')) setLanguage('zh-CN')
createApp(MonitorApp).use(i18n).mount('#app')
