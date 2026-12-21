import { createRouter, createWebHistory } from 'vue-router'
import { refreshSession } from './auth'
import { routerBase } from './runtimeConfig'
import Docs from './views/Docs.vue'
import DocWorkbench from './views/DocWorkbench.vue'
import Login from './views/Login.vue'
import Settings from './views/Settings.vue'
import Setup from './views/Setup.vue'

const router = createRouter({
  history: createWebHistory(routerBase()),
  routes: [
    { path: '/setup', name: 'setup', component: Setup, meta: { public: true } },
    { path: '/login', name: 'login', component: Login, meta: { public: true } },
    { path: '/', name: 'docs', component: Docs },
    { path: '/doc/:docId', name: 'doc', component: DocWorkbench },
    { path: '/settings', name: 'settings', component: Settings },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.beforeEach(async (to) => {
  try {
    const sess = await refreshSession()
    if (sess.auth_mode === 'local') {
      return to.path === '/login' || to.path === '/setup' ? { path: '/' } : true
    }
    if (!sess.initialized) {
      return to.path === '/setup' ? true : { path: '/setup' }
    }
    if (!sess.authenticated) {
      if (to.path === '/login') return true
      if (to.path === '/setup') return { path: '/login' }
      return { path: '/login', query: to.fullPath && to.fullPath !== '/' ? { next: to.fullPath } : undefined }
    }
    if (to.path === '/login' || to.path === '/setup') {
      return { path: '/' }
    }
    return true
  } catch {
    return to.path === '/login' || to.path === '/setup' ? true : { path: '/login' }
  }
})

export default router
