/* 后端调用封装。
 *
 * 操作人姓名是中文，而 HTTP 头只能承载 ASCII —— 必须 encodeURIComponent
 * 后再放进 X-Operator，后端会解回来。直接塞中文会在部分浏览器里抛异常。
 */

import { reactive } from 'vue'

const OPERATOR_KEY = 'entti.operator'

function readStored(key, fallback = '') {
  try {
    return localStorage.getItem(key) ?? fallback
  } catch {
    return fallback // 隐私模式 / 站点数据被禁用
  }
}

function writeStored(key, value) {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* 存不下就算了，只是个便利 */
  }
}

export const session = reactive({
  operator: readStored(OPERATOR_KEY),
  adminToken: '',
})

export function setOperator(name) {
  session.operator = name || ''
  writeStored(OPERATOR_KEY, session.operator)
}

export class ApiError extends Error {
  constructor(status, detail) {
    const message =
      typeof detail === 'string'
        ? detail
        : detail?.message || `请求失败（${status}）`
    super(message)
    this.status = status
    this.detail = detail
  }
}

async function request(method, path, body, { admin = false, raw = false } = {}) {
  const headers = {}
  if (session.operator) headers['X-Operator'] = encodeURIComponent(session.operator)
  if (admin && session.adminToken) headers['X-Admin-Token'] = session.adminToken
  if (body !== undefined) headers['Content-Type'] = raw ? 'application/octet-stream' : 'application/json'

  let res
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      body: body === undefined || raw ? body : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, '连不上服务器，请确认系统正在运行并检查网络')
  }

  if (res.status === 204) return null
  const text = await res.text()
  let payload = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      payload = text
    }
  }
  if (!res.ok) throw new ApiError(res.status, payload?.detail ?? payload)
  return payload
}

/** 删除病例：连带其术前登记行；已有视频移入回收目录。不需要管理口令。 */
export function deleteCase(id) {
  return request('DELETE', `/cases/${id}`)
}

export const api = {
  get: (p) => request('GET', p),
  post: (p, b, o) => request('POST', p, b ?? {}, o),
  put: (p, b, o) => request('PUT', p, b ?? {}, o),
  /** 请求体就是文件本身（同视频直传，不走 multipart）；file 是 File/Blob */
  postFile: (p, file) => request('POST', p, file, { raw: true }),
  del: (p, o) => request('DELETE', p, undefined, o),
}

export function qs(params) {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === '') continue
    sp.append(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ''
}

export function fmtBytes(n) {
  if (!n && n !== 0) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = n
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i += 1
  }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`
}

export function fmtDuration(sec) {
  if (sec === null || sec === undefined) return '—'
  const s = Math.round(sec)
  const m = Math.floor(s / 60)
  return `${m}:${String(s % 60).padStart(2, '0')}`
}

export function today() {
  return new Date().toLocaleDateString('sv-SE') // YYYY-MM-DD，本地时区
}
