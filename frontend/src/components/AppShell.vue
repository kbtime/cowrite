<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { logout, sessionState } from '../auth'
import { getRuntimeConfig } from '../runtimeConfig'
import AppIcon from './AppIcon.vue'

defineProps<{ compact?: boolean }>()

const route = useRoute()
const router = useRouter()
const runtime = getRuntimeConfig()

const authMode = computed(() => (sessionState.loaded ? sessionState.auth_mode : runtime.authMode))
const isLocalMode = computed(() => authMode.value === 'local')
const isDocs = computed(() => route.path === '/' || route.path.startsWith('/doc/') || route.name === 'doc')
const isSettings = computed(() => route.path.startsWith('/settings'))

async function onLogout() {
  await logout()
  await router.replace({ path: '/login', query: { logged_out: '1' } })
}
</script>

<template>
  <div class="cw-shell cw-workbench-shell">
    <header class="cw-topbar">
      <div class="cw-topbar-left">
        <RouterLink to="/" class="cw-brand">
          <span class="cw-brand-mark" aria-hidden="true"><AppIcon name="brand" /></span>
          <span>双写</span>
          <span class="cw-brand-en">CoWrite</span>
        </RouterLink>
        <span v-if="isLocalMode" class="cw-mode-badge" data-local-mode-badge title="当前为本机免登模式（仅限 127.0.0.1 回环访问）">
          <AppIcon name="shield" />
          <span>本机模式</span>
        </span>
      </div>
      <nav class="cw-nav" aria-label="主导航">
        <RouterLink to="/" class="cw-nav-link" :class="{ active: isDocs }" title="文档">
          <AppIcon name="book" />
          <span class="cw-nav-label">文档</span>
        </RouterLink>
        <RouterLink to="/settings" class="cw-nav-link" :class="{ active: isSettings }" title="设置">
          <AppIcon name="settings" />
          <span class="cw-nav-label">设置</span>
        </RouterLink>
        <button v-if="!isLocalMode" type="button" class="cw-nav-link" title="退出登录" aria-label="退出登录" @click="onLogout">
          <AppIcon name="logout" />
          <span class="cw-nav-label">退出登录</span>
        </button>
      </nav>
    </header>
    <main class="cw-main page-content">
      <slot />
    </main>
    <footer v-if="!compact" class="cw-footer">
      双写 CoWrite · 廖宏（lhong）独立开发 · 公众号：宏大大的AI幻觉 · Apache-2.0
    </footer>
  </div>
</template>
