import { setupLayouts } from 'virtual:generated-layouts'
import { createRouter, createMemoryHistory, createWebHistory } from 'vue-router'
// @ts-ignore
import generatedRoutes from '~pages'
import { createRouterGuard } from './guard'
import { tutorialDocument } from '@/tutorial/document'

const routes = setupLayouts(generatedRoutes)
const router = createRouter({
  history: tutorialDocument ? createMemoryHistory() : createWebHistory(import.meta.env.BASE_URL),
  routes,
  scrollBehavior() {
    return {
      x: 0,
      y: 0,
      behavior: 'smooth'
    }
  },
})

if (!tutorialDocument) {
  router.beforeEach(to => {
    // A separate tab can open the tutorial without unloading unsaved work.
    if (to.meta.tutorial) return false
    // There is no 404 page; send unknown addresses home instead of rendering a blank screen.
    if (!to.matched.length) return '/'
  })
  createRouterGuard(router)
}

export default router
