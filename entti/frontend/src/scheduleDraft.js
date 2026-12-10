// Unchecked rows stay in the preview only; they never enter the registration request.
export function registrationSelection(rows) {
  const checked = rows.filter((row) => row.selected === true)
  return { rows: checked, checkedCount: checked.length }
}

// Server error row numbers refer to the filtered request, not the full preview.
export function remainingDraftRows(preview, submitted, invalid, errors = []) {
  const keep = new Set(invalid)
  const sent = new Set(submitted)
  for (const error of errors) {
    const row = submitted[error.row - 1]
    if (row) keep.add(row)
  }
  return preview.filter((row) => !sent.has(row) || keep.has(row))
}

// Compare against the current day's registered rows, never the stale import flag.
// IDs are opaque text: whitespace and case are significant when both are present.
export function reconcileDraftRows(preview, registered) {
  const text = (value) => String(value ?? '').trim()
  const id = (row) => String(row.hospital_id ?? '')
  const hasId = (row) => !!id(row).trim()
  let removed = 0
  const rows = []
  for (const row of preview) {
    const slot = registered.filter((r) => text(r.room) === text(row.room))
    let matches = hasId(row) ? slot.filter((r) => id(r) === id(row)) : []
    if (!matches.length && text(row.name)) {
      matches = slot.filter((r) => text(r.name) === text(row.name) && (!hasId(row) || !hasId(r)))
    }
    // Ambiguous identities stay visible for manual review.
    const hit = matches.length === 1 ? matches[0] : null
    const unchanged = hit && ['name', 'surgery_name', 'second_line', 'first_line']
      .every((key) => text(row[key]) === text(hit[key]))
      && (!hasId(row) || id(row) === id(hit))
      && Object.entries(row.prefill || {}).every(([key,value]) => value === (hit.prefill || {})[key])
    if (unchanged) { removed++; continue }
    rows.push(row.registered === !!hit ? row : { ...row, registered: !!hit })
  }
  return { rows, removed }
}
