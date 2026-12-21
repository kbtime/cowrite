<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { errorMessage, request } from '../api'
import { clearOidcAutoLoginGuard, OIDC_AUTO_LOGIN_GUARD_KEY, refreshSession, sessionState } from '../auth'
import { oidcRedirect } from '../oidcRedirect'
import { apiUrl, appUrl, getRuntimeConfig } from '../runtimeConfig'
import AppIcon from '../components/AppIcon.vue'

const AUTO_LOGIN_COOLDOWN_MS = 30_000

const SSO_ERROR_MESSAGES: Record<string, string> = {
  oidc_forbidden: '当前 SSO 账号不在允许白名单内',
  oidc_state_invalid: 'SSO 登录状态已失效，请重新发起',
  oidc_invalid_callback: 'SSO 回调参数缺失，请重新发起',
  oidc_discovery_failed: '暂时无法连接单点登录服务，可重试或使用本地密码登录',
  oidc_token_failed: '暂时无法连接单点登录服务，可重试或使用本地密码登录',
  oidc_jwks_failed: '暂时无法连接单点登录服务，可重试或使用本地密码登录',
  access_denied: '单点登录已被拒绝',
}

const route = useRoute()
const router = useRouter()
const runtime = getRuntimeConfig()

const ssoErrorCode = computed(() => (typeof route.query.sso_error === 'string' ? route.query.sso_error : ''))
const hasSsoError = computed(() => ssoErrorCode.value.length > 0)

function formatSsoError(code: string): string {
  return SSO_ERROR_MESSAGES[code] || `SSO 登录未完成：${code}`
}

const username = ref('')
const password = ref('')
const busy = ref(false)
const autoLoginPaused = ref(false)
const error = ref(hasSsoError.value ? formatSsoError(ssoErrorCode.value) : '')

const oidcEnabled = computed(() => sessionState.oidc_enabled || runtime.oidcEnabled)
const oidcAutoLogin = computed(() => sessionState.oidc_auto_login || runtime.oidcAutoLogin)
const oidcLabel = computed(() => {
  if (hasSsoError.value || autoLoginPaused.value) return '重新 SSO 登录'
  return sessionState.oidc_button_label || '使用 SSO 登录'
})
const isLocalFallback = computed(() => route.query.local === '1')
const isLoggedOut = computed(() => route.query.logged_out === '1')

function safeNextTarget(raw: unknown): string {
  if (typeof raw !== 'string') return appUrl('/')
  const val = raw.trim()
  if (!val || !val.startsWith('/') || val.startsWith('//') || val.includes('\\')) return appUrl('/')
  const bp = runtime.basePath
  if (!bp) return val
  if (val === '/' || val === bp) return `${bp}/`
  if (val.startsWith(`${bp}/`) || val.startsWith(`${bp}?`)) return val
  return `${bp}${val}`
}

const oidcHref = computed(() => {
  const base = apiUrl('/api/auth/oidc/login')
  const next = safeNextTarget(route.query.next)
  return `${base}?next=${encodeURIComponent(next)}`
})

const shouldAutoLogin = computed(
  () =>
    oidcEnabled.value &&
    oidcAutoLogin.value &&
    !sessionState.authenticated &&
    !isLocalFallback.value &&
    !isLoggedOut.value &&
    !hasSsoError.value,
)

function readLastAutoLoginTs(): number | null {
  try {
    const raw = sessionStorage.getItem(OIDC_AUTO_LOGIN_GUARD_KEY)
    if (!raw) return null
    const parsed = Number(raw)
    return Number.isFinite(parsed) ? parsed : null
  } catch {
    return null
  }
}

function recordAutoLoginTs(now: number): void {
  try {
    sessionStorage.setItem(OIDC_AUTO_LOGIN_GUARD_KEY, String(now))
  } catch {
    // Ignore storage write errors in restricted contexts.
  }
}

function onManualSsoClick(): void {
  clearOidcAutoLoginGuard()
}

onMounted(() => {
  if (!shouldAutoLogin.value) return
  const now = Date.now()
  const lastTs = readLastAutoLoginTs()
  if (lastTs !== null && now - lastTs >= 0 && now - lastTs < AUTO_LOGIN_COOLDOWN_MS) {
    autoLoginPaused.value = true
    error.value = '刚刚已尝试自动单点登录但未完成，已暂停自动跳转以防循环。请点击下方「重新 SSO 登录」重试，或使用本地账号密码登录。'
    return
  }
  recordAutoLoginTs(now)
  oidcRedirect.replace(oidcHref.value)
})

async function submit() {
  error.value = ''
  busy.value = true
  try {
    await request('/api/auth/login', {
      method: 'POST',
      body: { username: username.value.trim(), password: password.value },
      localErrors: true,
    })
    await refreshSession(true)
    const rawNext = typeof route.query.next === 'string' ? route.query.next.trim() : ''
    const redirect = rawNext.startsWith('/') && !rawNext.startsWith('//') && !rawNext.includes('\\') ? rawNext : '/'
    await router.replace(redirect)
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="cw-auth-page">
    <div class="cw-auth-card">
      <div class="cw-auth-head">
        <span class="cw-brand-mark" aria-hidden="true"><AppIcon name="brand" /></span>
        <h1 class="cw-auth-title">登录双写 CoWrite</h1>
      </div>
      <p class="cw-auth-sub">人机协同审阅与修订 Markdown 文档工作台</p>

      <form class="cw-form" @submit.prevent="submit">
        <p v-if="error" class="cw-alert" role="alert">{{ error }}</p>
        <label class="cw-field">
          <span class="cw-label">用户名</span>
          <input v-model="username" class="cw-input" autocomplete="username" required />
        </label>
        <label class="cw-field">
          <span class="cw-label">密码</span>
          <input v-model="password" type="password" class="cw-input" autocomplete="current-password" required />
        </label>
        <button type="submit" class="cw-btn cw-btn-primary" :disabled="busy">
          {{ busy ? '登录中…' : '登录' }}
        </button>
      </form>

      <template v-if="oidcEnabled">
        <div style="margin:16px 0;text-align:center;color:var(--cw-muted);font-size:12px">或</div>
        <a :href="oidcHref" class="cw-btn" style="width:100%;text-decoration:none" @click="onManualSsoClick">
          <AppIcon name="shield" />{{ oidcLabel }}
        </a>
      </template>
    </div>
    <p class="cw-hint" style="margin-top:16px">双写 CoWrite · 廖宏（lhong）独立开发 · Apache-2.0</p>
  </div>
</template>
