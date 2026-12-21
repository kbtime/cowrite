<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { errorMessage, request } from '../api'
import { refreshSession } from '../auth'
import AppIcon from '../components/AppIcon.vue'

const router = useRouter()
const username = ref('admin')
const displayName = ref('管理员')
const password = ref('')
const confirmPassword = ref('')
const busy = ref(false)
const error = ref('')

async function submit() {
  error.value = ''
  if (password.value !== confirmPassword.value) {
    error.value = '两次输入的密码不一致'
    return
  }
  busy.value = true
  try {
    await request('/api/auth/setup', {
      method: 'POST',
      body: { username: username.value.trim(), display_name: displayName.value.trim() || '管理员', password: password.value },
      localErrors: true,
    })
    await refreshSession(true)
    await router.replace('/')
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
        <h1 class="cw-auth-title">初始化双写 CoWrite</h1>
      </div>
      <p class="cw-auth-sub">首次启动，请创建唯一的管理员账号。完成后即可开始审阅文档与接入 Agent。</p>

      <form class="cw-form" @submit.prevent="submit">
        <p v-if="error" class="cw-alert" role="alert">{{ error }}</p>
        <label class="cw-field">
          <span class="cw-label">管理员用户名</span>
          <input v-model="username" class="cw-input" autocomplete="username" required minlength="2" maxlength="64" pattern="[A-Za-z0-9_.-]+" />
        </label>
        <label class="cw-field">
          <span class="cw-label">显示名称</span>
          <input v-model="displayName" class="cw-input" maxlength="100" required />
        </label>
        <label class="cw-field">
          <span class="cw-label">登录密码</span>
          <input v-model="password" type="password" class="cw-input" autocomplete="new-password" required minlength="8" maxlength="64" placeholder="至少 8 位，包含字母和数字" />
        </label>
        <label class="cw-field">
          <span class="cw-label">确认密码</span>
          <input v-model="confirmPassword" type="password" class="cw-input" autocomplete="new-password" required minlength="8" maxlength="64" />
        </label>
        <button type="submit" class="cw-btn cw-btn-primary" :disabled="busy">
          <AppIcon name="shield" />{{ busy ? '正在初始化…' : '创建管理员并进入工作台' }}
        </button>
      </form>
    </div>
    <p class="cw-hint" style="margin-top:16px">双写 CoWrite · 廖宏（lhong）独立开发 · Apache-2.0</p>
  </div>
</template>
