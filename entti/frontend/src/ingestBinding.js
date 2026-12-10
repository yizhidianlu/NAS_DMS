import { reactive } from 'vue'

// All requests belong to a file/date/query selection. Late responses cannot
// restore a previous patient's preview or submit it with a different file.
export function createBinding(api, date) {
  const state = reactive({ file: null, date, query: '', page: 1, total: 0,
    candidates: [], preview: null, searching: false, binding: false })
  let revision = 0
  function invalidate() {
    ++revision
    state.preview = null
    state.candidates = []
    state.total = 0
    state.searching = state.binding = false
  }
  async function search(page = 1) {
    invalidate()
    state.page = page
    if (!state.file || !state.date) return
    const token = revision
    state.searching = true
    const params = new URLSearchParams({ date_from: state.date, date_to: state.date,
      q: state.query, page: String(page), size: '50' })
    try {
      const result = await api.get(`/cases?${params}`)
      if (token !== revision) return
      state.candidates = result.items
      state.total = result.total
    } catch (e) { if (token === revision) throw e }
    finally { if (token === revision) state.searching = false }
  }
  async function pick(file) {
    state.file = file
    return search()
  }
  async function bind(c) {
    if (!state.file || c.surgery_date !== state.date) return
    const token = ++revision
    state.preview = null
    state.binding = true
    const payload = { rel_path: state.file.rel_path, case_id: c.id,
      expected_surgery_date: state.date }
    try {
      const result = await api.post('/inbox/preview', payload)
      if (token !== revision) return
      state.preview = { ...result, case: c, payload }
    } catch (e) { if (token === revision) throw e }
    finally { if (token === revision) state.binding = false }
  }
  function payload() {
    const p = state.preview?.payload
    return p && p.rel_path === state.file?.rel_path && p.expected_surgery_date === state.date
      ? { ...p } : null
  }
  function clear() { invalidate(); state.file = null }
  return { state, invalidate, search, pick, bind, payload, clear }
}
