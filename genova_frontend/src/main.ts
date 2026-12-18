import { tutorialDocument } from './tutorial/document'
import { createApp } from 'vue'
import App from './App.vue'
import { setupPlugins } from './plugins'
import router from './router'
import '@fontsource-variable/inter'
import './assets/index.css'
import './assets/themes.css'
import i18n from './i18n'
import websocket from './utils/websocket.ts'

// The development schema has no production variables to validate.
if (import.meta.env.DEV) void import('@/utils/env')

async function bootstrap() {
  const app = createApp(App)
  setupPlugins(app)
  if (tutorialDocument) {
    const { start } = await import('./tutorial/v2/navigation')
    await start(router)
  }
  app.use(router)
  app.use(i18n)
  app.provide('websocket', websocket)
  app.mount('#app')
}

bootstrap()
