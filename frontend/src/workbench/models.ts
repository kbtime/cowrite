import { request } from '../api'

export const modelPurposes = [
  { key: 'draft', label: '写新稿', hint: '根据写作要求和参考资料起草' },
  { key: 'revise', label: '润色与改写', hint: '润色正文，执行修订' },
  { key: 'organize', label: '标签与分类', hint: '建议标签和已有文件夹' },
] as const

export type ModelPurpose = typeof modelPurposes[number]['key']
export type ModelDefaults = Record<ModelPurpose, string> & { suggest_organization: boolean }

export interface ModelOption {
  id: string
  label: string
  model: string
  connection_name: string
  base_url: string
  configured: boolean
  confirmation: string
  currency?: string | null
  input_price?: string | null
  output_price?: string | null
}

export interface ConnectionModel {
  id?: number
  provider_model: string
  label: string
  currency: string | null
  input_price: string | null
  output_price: string | null
}

export interface Connection {
  id: number
  name: string
  base_url: string
  configured: boolean
  api_key_masked: string
  api_key_configured: boolean
  timeout_s: number
  include_stream_usage: boolean
  version: number
  tested_at: string | null
  test_ok: boolean | null
  models: ConnectionModel[]
}

export interface ModelCatalog {
  connections: Connection[]
  options: ModelOption[]
  defaults: ModelDefaults
}

export interface ModelChoice {
  model_id: string
  model_confirmation: string
}

export async function loadModelCatalog() {
  const data = await request<ModelCatalog>('/api/settings/models')
  if (!Array.isArray(data.options) || !data.defaults) throw new Error('无法读取模型设置')
  return data
}

export function findModel(catalog: ModelCatalog | null, purpose: ModelPurpose, choice = '') {
  return catalog?.options.find(option => option.id === (choice || catalog.defaults[purpose]))
}

export function routeFields(option: ModelOption | undefined): ModelChoice | undefined {
  return option ? { model_id: option.id, model_confirmation: option.confirmation } : undefined
}
