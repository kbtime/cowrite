import { describe, expect, it, afterEach } from 'vitest'
import { apiUrl, appUrl, docRoutePath, getRuntimeConfig, publicApiBaseUrl, publicBaseUrl, routerBase } from '../src/runtimeConfig'
import {
  agentAccessPrompt,
  cowriteApiEndpoint,
  cowriteCliDownloadUrls,
  posixRemoteInstallScript,
  psSingleQuote,
  sanitizeSingleLine,
  shellSingleQuote,
  windowsRemoteInstallScript,
} from '../src/workbench/cliGuide'

afterEach(() => {
  delete window.__COWRITE_CONFIG__
})

describe('runtimeConfig', () => {
  it('defaults to root path and password mode when runtime config is unset', () => {
    const cfg = getRuntimeConfig()
    expect(cfg.basePath).toBe('')
    expect(cfg.authMode).toBe('password')
    expect(routerBase()).toBe('/')
    expect(apiUrl('/api/docs')).toBe('/api/docs')
    expect(apiUrl('/docs')).toBe('/api/docs')
    expect(appUrl('/doc/d1')).toBe('/doc/d1')
    expect(docRoutePath('doc_1')).toBe('/doc/doc_1')
  })

  it('adapts seamlessly to subpath deployment and disables OIDC in local mode', () => {
    window.__COWRITE_CONFIG__ = {
      basePath: '/cowrite/',
      publicBaseUrl: 'https://docs.example.com/cowrite',
      authMode: 'password',
      oidcEnabled: true,
    }
    const cfg = getRuntimeConfig()
    expect(cfg.basePath).toBe('/cowrite')
    expect(routerBase()).toBe('/cowrite/')
    expect(apiUrl('/api/docs')).toBe('/cowrite/api/docs')
    expect(apiUrl('/auth/session')).toBe('/cowrite/api/auth/session')
    expect(appUrl('/settings')).toBe('/cowrite/settings')
    expect(publicBaseUrl()).toBe('https://docs.example.com/cowrite')
    expect(publicApiBaseUrl()).toBe('https://docs.example.com/cowrite/api')
    expect(cfg.oidcEnabled).toBe(true)
    expect(docRoutePath('doc_1')).toBe('/doc/doc_1')

    window.__COWRITE_CONFIG__ = {
      authMode: 'local',
      oidcEnabled: true,
      oidcAutoLogin: true,
    }
    const localCfg = getRuntimeConfig()
    expect(localCfg.authMode).toBe('local')
    expect(localCfg.oidcEnabled).toBe(false)
    expect(localCfg.oidcAutoLogin).toBe(false)
  })
})

describe('cliGuide SSOT & sanitization', () => {
  it('builds a concise 4-line bootstrap prompt without leaking secrets', () => {
    const prompt = agentAccessPrompt('https://docs.example.com/cowrite/')
    const lines = prompt.split('\n')
    expect(lines).toHaveLength(4)
    expect(prompt).toContain('https://docs.example.com/cowrite/api/cli/README.md')
    expect(prompt).toContain('0600')
    expect(prompt).not.toContain('cw_')
    expect(prompt).not.toContain('curl -fsSL')
  })

  it('sanitizes control characters and quotes shell/PowerShell tokens safely', () => {
    expect(sanitizeSingleLine('abc\r\n$(id)\x00')).toBe('abc$(id)')
    expect(shellSingleQuote("a'b\nc")).toBe("'a'\\''bc'")
    expect(psSingleQuote("a'b\rc")).toBe("'a''bc'")
    expect(cowriteApiEndpoint('https://docs.example.com/cowrite')).toBe('https://docs.example.com/cowrite/api')
    const urls = cowriteCliDownloadUrls('https://docs.example.com/cowrite/')
    expect(urls.script).toBe('https://docs.example.com/cowrite/api/cli/cowrite.py')
    const posix = posixRemoteInstallScript('https://docs.example.com', "cw_test'line\nbreak")
    expect(posix).toContain('chmod 600 "$TOKEN_FILE"')
    expect(posix).toContain("'cw_test'\\''linebreak'")
    const win = windowsRemoteInstallScript('https://docs.example.com', "cw_win'x\ny")
    expect(win).toContain("'cw_win''xy'")
  })
})
