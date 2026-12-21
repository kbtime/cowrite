<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { sessionState } from './auth'

const route = useRoute()
const router = useRouter()

function onSessionExpired() {
  if (sessionState.auth_mode === 'local') return
  sessionState.authenticated = false
  sessionState.user = null
  if (router.currentRoute.value.path !== '/login' && router.currentRoute.value.path !== '/setup') {
    void router.replace({ path: '/login', query: { next: router.currentRoute.value.fullPath } })
  }
}

onMounted(() => {
  window.addEventListener('cowrite:session-expired', onSessionExpired)
})

onBeforeUnmount(() => {
  window.removeEventListener('cowrite:session-expired', onSessionExpired)
})
</script>

<template>
  <RouterView :key="route.path" />
</template>
