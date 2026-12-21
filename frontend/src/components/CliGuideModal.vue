<script setup lang="ts">
import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import {
  agentAccessPrompt,
  cowriteCliDownloadUrls,
  posixRemoteInstallScript,
  windowsRemoteInstallScript,
} from '../workbench/cliGuide'
import { publicBaseUrl } from '../runtimeConfig'

const emit = defineEmits<{ close: [] }>()

const tab = ref<'agent' | 'posix' | 'windows'>('agent')
const copied = ref('')
const base = computed(() => publicBaseUrl())
const urls = computed(() => cowriteCliDownloadUrls(base.value))
const promptText = computed(() => agentAccessPrompt(base.value))
const posixText = computed(() => posixRemoteInstallScript(base.value))
const winText = computed(() => windowsRemoteInstallScript(base.value))

async function copy(key: string, text: string) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = key
    setTimeout(() => {
      if (copied.value === key) copied.value = ''
    }, 1800)
  } catch {
    copied.value = ''
  }
}
</script>

<template>
  <div class="cw-modal-backdrop" role="dialog" aria-modal="true" aria-label="CLI 接入说明" @click.self="emit('close')">
    <div class="cw-modal-panel">
      <div class="cw-modal-head">
        <h2>外部 Agent CLI 接入说明</h2>
        <button type="button" class="cw-btn" aria-label="关闭" @click="emit('close')">
          <AppIcon name="x" />关闭
        </button>
      </div>

      <div class="cw-tabs" role="tablist">
        <button type="button" role="tab" class="cw-tab" :class="{ active: tab === 'agent' }" :aria-selected="tab === 'agent'" @click="tab = 'agent'">
          <AppIcon name="sparkles" />发给 Agent（4 行自举）
        </button>
        <button type="button" role="tab" class="cw-tab" :class="{ active: tab === 'posix' }" :aria-selected="tab === 'posix'" @click="tab = 'posix'">
          <AppIcon name="terminal" />macOS / Linux
        </button>
        <button type="button" role="tab" class="cw-tab" :class="{ active: tab === 'windows' }" :aria-selected="tab === 'windows'" @click="tab = 'windows'">
          <AppIcon name="terminal" />Windows
        </button>
      </div>

      <div v-if="tab === 'agent'" class="cw-form">
        <p class="cw-warn">
          不含明文 Token。请先在目标机器落盘 <code>0600</code> Token 文件，再把下方 4 行指令发给任意 Agent 自动拉取安装。
        </p>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <span class="cw-label">SSOT 自举接入 Prompt</span>
          <button type="button" class="cw-btn" data-copy-prompt @click="copy('agent', promptText)">
            <AppIcon :name="copied === 'agent' ? 'check' : 'copy'" />{{ copied === 'agent' ? '已复制' : '一键复制' }}
          </button>
        </div>
        <pre class="cw-code" data-cli-agent-prompt>{{ promptText }}</pre>
        <p class="cw-hint">
          受鉴权资产地址：<code>{{ urls.readme }}</code>、<code>{{ urls.script }}</code>、<code>{{ urls.skill }}</code>。
        </p>
      </div>

      <div v-else-if="tab === 'posix'" class="cw-form">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <span class="cw-label">远程拉取并安装到 ~/.local/bin/cowrite</span>
          <button type="button" class="cw-btn" @click="copy('posix', posixText)">
            <AppIcon :name="copied === 'posix' ? 'check' : 'copy'" />{{ copied === 'posix' ? '已复制' : '一键复制' }}
          </button>
        </div>
        <pre class="cw-code">{{ posixText }}</pre>
      </div>

      <div v-else class="cw-form">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <span class="cw-label">Windows PowerShell 安装脚本</span>
          <button type="button" class="cw-btn" @click="copy('win', winText)">
            <AppIcon :name="copied === 'win' ? 'check' : 'copy'" />{{ copied === 'win' ? '已复制' : '一键复制' }}
          </button>
        </div>
        <pre class="cw-code">{{ winText }}</pre>
      </div>
    </div>
  </div>
</template>
