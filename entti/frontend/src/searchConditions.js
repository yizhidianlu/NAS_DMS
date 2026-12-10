const operators = {
  text: ['contains'],
  number: ['range'],
  date: ['range'],
  choice: ['eq'],
  multi: ['all', 'any'],
}

export const operatorLabels = {
  contains: '包含文字', range: '范围（含边界）', eq: '等于',
  all: '包含全部所选项', any: '包含任一所选项',
  present: '已填写', missing: '未填写',
}

export function operatorsFor(field) {
  return [...operators[field.type], 'present', 'missing']
}

export function matchingSections(sections, query) {
  const term = query.trim().toLowerCase()
  if (!term) return sections
  return sections.map(section => {
    if (section.title.toLowerCase().includes(term)) return section
    const fields = section.fields.filter(field => field.label.toLowerCase().includes(term)
      || field.options?.some(option => option.label.toLowerCase().includes(term)))
    return { ...section, fields }
  }).filter(section => section.fields.length)
}

const filled = value => value !== '' && value != null

export function searchFilters(rows, fields) {
  return rows.filter(row => row.field).map(row => {
    const field = fields.get(row.field)
    const filter = { field: row.field, op: row.op }
    if (row.op === 'present' || row.op === 'missing') return filter
    if (row.op === 'range') {
      const bounds = {}
      for (const key of ['min', 'max']) {
        if (!filled(row[key])) continue
        const value = field.type === 'number' ? Number(row[key]) : row[key]
        if (field.type === 'number' && !Number.isFinite(value)) {
          throw new Error(`「${field.label}」请输入有效数字`)
        }
        bounds[key] = value
      }
      if (!Object.keys(bounds).length) throw new Error(`「${field.label}」请至少填写一个范围边界`)
      if (bounds.min != null && bounds.max != null && bounds.min > bounds.max) {
        throw new Error(`「${field.label}」的起始值应小于或等于截止值`)
      }
      return { ...filter, value: bounds }
    }
    if (row.op === 'contains') {
      const value = (row.value ?? '').trim()
      if (!value) throw new Error(`「${field.label}」请输入要查找的文字`)
      return { ...filter, value }
    }
    if (row.op === 'any' || row.op === 'all') {
      if (!row.value?.length) throw new Error(`「${field.label}」请至少选择一项`)
      return { ...filter, value: [...row.value] }
    }
    if (!filled(row.value)) throw new Error(`「${field.label}」请选择一项`)
    return { ...filter, value: row.value }
  })
}
