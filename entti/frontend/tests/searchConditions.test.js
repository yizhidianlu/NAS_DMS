import assert from 'node:assert/strict'
import test from 'node:test'
import { matchingSections, operatorsFor, searchFilters } from '../src/searchConditions.js'

const sections = [
  { id: 'demographics', title: '患者人口学资料', fields: [
    { key: 'age', label: '年龄', type: 'number' },
    { key: 'diagnosis', label: '疾病诊断', type: 'text' },
    { key: 'history', label: '既往插管困难史', type: 'choice', options: [{ value: false, label: '无' }] },
    { key: 'surgery_date', label: '手术日期', type: 'date' },
  ] },
  { id: 'airway', title: '气道相关疾病', fields: [
    { key: 'findings', label: '病变', type: 'multi', options: [{ value: 'hypopharynx', label: '下咽肿物' }] },
  ] },
]
const fields = new Map(sections.flatMap(section => section.fields.map(field => [field.key, field])))

test('栏目可按章节名、栏目名和表单选项查找', () => {
  assert.equal(matchingSections(sections, '人口学')[0].fields.length, 4)
  assert.deepEqual(matchingSections(sections, '年龄')[0].fields.map(field => field.key), ['age'])
  assert.deepEqual(matchingSections(sections, '下咽肿物')[0].fields.map(field => field.key), ['findings'])
  assert.deepEqual(matchingSections(sections, '没有这个字段'), [])
})

test('多条件保留零、否、单端范围和多选的全部或任一含义', () => {
  const criteria = searchFilters([
    { field: '', op: '' },
    { field: 'history', op: 'eq', value: false },
    { field: 'age', op: 'range', min: 0, max: '' },
    { field: 'findings', op: 'any', value: ['hypopharynx'] },
    { field: 'diagnosis', op: 'missing', value: '之前的关键词' },
  ], fields)
  assert.deepEqual(criteria, [
    { field: 'history', op: 'eq', value: false },
    { field: 'age', op: 'range', value: { min: 0 } },
    { field: 'findings', op: 'any', value: ['hypopharynx'] },
    { field: 'diagnosis', op: 'missing' },
  ])
  assert.deepEqual(operatorsFor(fields.get('findings')), ['all','any','present','missing'])
})

test('已选栏目缺值或日期及数值范围倒置时阻止提交', () => {
  for (const row of [
    { field: 'surgery_date', op: 'range', min: '2026-12-02', max: '2026-12-01' },
    { field: 'age', op: 'range', min: 10, max: 0 },
    { field: 'age', op: 'range' },
    { field: 'history', op: 'eq', value: null },
    { field: 'diagnosis', op: 'contains', value: ' ' },
    { field: 'findings', op: 'all', value: [] },
  ]) {
    assert.throws(() => searchFilters([row], fields), { message: new RegExp(fields.get(row.field).label) })
  }
})
