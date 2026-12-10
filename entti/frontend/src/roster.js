/* 术间目录与人员名单（来自排班系统的静态快照，后端 /api/roster）。
 * 整个页面只取一次；术前登记、缺项漏项等页面共用。 */
import { reactive } from 'vue'
import { api } from './api.js'

export const roster = reactive({ loaded: false, sites: [], people: [], tiers: {}, version: '' })

let pending = null
export function loadRoster() {
  if (!pending) {
    pending = api
      .get('/roster')
      .then((r) => {
        Object.assign(roster, { loaded: true, sites: r.sites || [], people: r.people || [],
                                tiers: r.tiers || {}, version: r.version || '' })
      })
      .catch((e) => {
        pending = null // 失败了允许下次重试
        throw e
      })
  }
  return pending
}

export function roomCodes() {
  return roster.sites.flatMap((s) => s.areas.flatMap((a) => a.rooms))
}

/* 与后端 normalize_room 同一口径：去空白转大写，「J1」「j01」→「J01」；
 * 只有能在目录里找到时才改写，PDE3 这类本来不补零的保持原样，目录外的新间照原样保留 */
export function normalizeRoom(text) {
  const t = String(text ?? '').replace(/\s+/g, '').toUpperCase()
  if (!t) return ''
  const codes = roomCodes()
  if (codes.includes(t)) return t
  const m = t.match(/^([A-Z]+)0*(\d+)$/)
  if (m) {
    const n = Number(m[2])
    for (const cand of [`${m[1]}${String(n).padStart(2, '0')}`, `${m[1]}${n}`]) {
      if (codes.includes(cand)) return cand
    }
  }
  return t
}

/* line: 'second' 只列二线能力者，'first' 只列一线能力者 */
export function peopleFor(line) {
  const key = line === 'second' ? 'second_line' : 'first_line'
  return roster.people.filter((p) => p[key])
}

export function findPerson(name) {
  return roster.people.find((p) => p.name === name)
}

/* 快速检索：汉字包含、全拼前缀、首字母前缀都算命中（「hy」「hany」「韩」都能找到韩园） */
export function matchPerson(p, query) {
  const q = String(query || '').trim().toLowerCase()
  if (!q) return true
  return p.name.includes(q) || p.pinyin.startsWith(q) || p.initials.startsWith(q)
}
