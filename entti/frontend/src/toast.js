import { ElMessage, ElMessageBox } from 'element-plus'

const TYPE = { ok: 'success', warn: 'warning', late: 'error', info: 'info' }

export function toast(message, kind = 'ok') {
  ElMessage({ message, type: TYPE[kind] || 'success', duration: kind === 'late' ? 6000 : 3500 })
}

export function toastErr(e) {
  toast(e?.message || String(e), 'late')
}

/** 危险操作前的确认。取消时返回 false，不抛异常。 */
export async function confirmAction(message, title = '请确认') {
  try {
    await ElMessageBox.confirm(message, title, {
      confirmButtonText: '确定',
      cancelButtonText: '取消',
      type: 'warning',
    })
    return true
  } catch {
    return false
  }
}
