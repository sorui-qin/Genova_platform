import type { InternalAxiosRequestConfig } from 'axios'
import { guide, type LocalRequest } from './runtime'
import { handlers } from './chapters'

async function dispatch(req: LocalRequest) {
  if (req.method === 'GET' && req.path === '/api/v1/help') return (await import('../data/v2/metrics.json')).default
  const readOnly = req.method === 'GET' || /\/(postprocessing\/(results|export-counts)|property-optimization\/edit-candidates)$/.test(req.path)
  if (guide.paused.value && !readOnly) throw guide.reject('请先恢复引导。', 'Resume the guide first.')
  for (const handle of handlers) {
    const result = await handle(req)
    if (result !== undefined) return result
  }
  if (req.method === 'GET' && /^\/api\/v1\/(jobs|datasets|agent\/sessions|protein-contexts|prepared-receptors)$/.test(req.path)) return []
  console.info('[tutorial] unavailable', req.method, req.path)
  throw guide.reject('本例未保存此操作的结果。请按引导继续。', 'This action has no archived result. Follow the guide to continue.')
}

export async function localResponse(config: InternalAxiosRequestConfig) {
  const url = new URL(config.url || '', location.origin)
  const params = { ...Object.fromEntries(url.searchParams), ...config.params }
  const method = config.method?.toUpperCase() || 'GET'
  let body = config.data
  if (typeof body === 'string' && /^[\[{]/.test(body)) body = JSON.parse(body)
  const request = { path: url.pathname, method, params, body, responseType: config.responseType }
  const result: any = await dispatch(request)
  const wrapped = result?.headers && 'data' in result
  let data = wrapped ? result.data : result
  const headers: Record<string, string> = { ...result?.headers }
  if (data instanceof Blob) {
    headers['content-type'] = data.type
    if (config.responseType === 'text') data = await data.text()
    if (config.responseType === 'arraybuffer') data = await data.arrayBuffer()
  }
  if (Array.isArray(data)) headers['x-total-count'] ??= String(data.length)
  return { config, status: 200, statusText: 'OK', data, headers }
}
