export function mediaSource(caseId, item, kind = 'file') {
  return `/api/videos/${item.id}/${kind}?${new URLSearchParams({ case_id: String(caseId), sha256: item.sha256 })}`
}

export function mediaKey(caseId, item) {
  return `${caseId}:${item.id}:${item.sha256}`
}
