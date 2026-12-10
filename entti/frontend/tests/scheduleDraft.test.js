import test from 'node:test'
import assert from 'node:assert/strict'
import { registrationSelection, remainingDraftRows, reconcileDraftRows } from '../src/scheduleDraft.js'

const savedCase = () => ({ room: 'E05', name: '合成去重甲', hospital_id: ' A-01  8 ',
  surgery_name: '合成手术', second_line: '合成二线', first_line: '', selected: false })

test('new basic data requires explicit registration; old empty columns cannot erase saved data', () => {
  const saved = { ...savedCase(), prefill: { age: 56, sex: 'female' } }
  assert.equal(reconcileDraftRows([{...saved, prefill: {age:56,sex:'female',height_cm:162}}],[saved]).removed,0)
  assert.equal(reconcileDraftRows([{...saved, prefill: {age:57}}],[saved]).rows[0].registered,true)
  assert.equal(reconcileDraftRows([{...saved, prefill: {}}],[saved]).removed,1)
  assert.equal(reconcileDraftRows([{...saved}],[saved]).removed,1)
})

test('reloading a registered unchanged case removes it even with a stale import flag', () => {
  const saved = savedCase()
  const newRow = { ...saved, name: '合成待登记乙', hospital_id: 'B-02' }
  const result = reconcileDraftRows([{ ...saved, registered: false }, newRow], [saved])
  assert.equal(result.removed, 1)
  assert.equal(result.rows.length, 1)
  assert.equal(result.rows[0].name, newRow.name)
  assert.equal(result.rows[0].selected, false)
})

test('missing ID backfill and changed clinical information remain explicitly pending update', () => {
  const saved = savedCase()
  for (const [draft, stored] of [
    [saved, { ...saved, hospital_id: '' }],
    [{ ...saved, surgery_name: '合成修改后的手术' }, saved],
    [{ ...saved, first_line: '合成一线' }, saved],
  ]) {
    const result = reconcileDraftRows([draft], [stored])
    assert.equal(result.removed, 0)
    assert.equal(result.rows[0].registered, true)
    assert.equal(result.rows[0].selected, false)
    assert.equal(result.rows[0].hospital_id, draft.hospital_id)
  }
})

test('opaque IDs preserve spaces and case and different IDs never disappear', () => {
  const saved = savedCase()
  for (const hospital_id of ['A-01  8', ' a-01  8 ', ' A-01 8 ', ' A-01  9 ']) {
    const result = reconcileDraftRows([{ ...saved, hospital_id }], [saved])
    assert.equal(result.removed, 0)
    assert.equal(result.rows[0].hospital_id, hospital_id)
    assert.equal(result.rows[0].registered, false)
  }
})

test('an import without ID does not undo an existing ID or create a false pending update', () => {
  const saved = savedCase()
  assert.equal(reconcileDraftRows([{ ...saved, hospital_id: '' }], [saved]).removed, 1)
  assert.equal(reconcileDraftRows([{ ...saved, hospital_id: null }], [saved]).removed, 1)
})

test('ambiguous names, other rooms, and absent registrations remain in the pool', () => {
  const saved = savedCase()
  const noId = { ...saved, hospital_id: '' }
  assert.equal(reconcileDraftRows([noId], [saved, { ...saved, hospital_id: 'B' }]).removed, 0)
  assert.equal(reconcileDraftRows([saved], [{ ...saved, room: 'E06' }]).removed, 0)
  assert.equal(reconcileDraftRows([{ ...saved, registered: true }], []).rows[0].registered, false)
})

test('comparison matches trimmed registration fields but does not mutate remaining rows', () => {
  const saved = savedCase()
  const draft = { ...saved, name: ' 合成去重甲 ', first_line: null, notes: ['提示'] }
  assert.equal(reconcileDraftRows([draft], [saved]).removed, 1)
  const unselected = { ...saved, hospital_id: 'B', registered: false, selected: false }
  const result = reconcileDraftRows([draft, unselected], [saved])
  assert.equal(result.rows[0], unselected)
})

test('explicitly checking all cases submits all imported cases', () => {
  const rows = [{ selected: true }, { selected: true }]
  const result = registrationSelection(rows)
  assert.deepEqual(result.rows, rows)
  assert.equal(result.checkedCount, 2)
})

test('partial selection excludes unselected cases, including an incomplete case', () => {
  const rows = [{ name: '', selected: false }, { name: '合成患者乙', selected: true }]
  assert.deepEqual(registrationSelection(rows).rows, [rows[1]])
})

test('zero checked cases submits nothing and leaves the preview unchanged', () => {
  const rows = [{ selected: false }, { selected: false }]
  const result = registrationSelection(rows)
  assert.deepEqual(result.rows, [])
  assert.equal(result.checkedCount, 0)
  assert.ok(rows.every((row) => row.selected === false))
})

test('selection preserves raw identifiers and the original row identity', () => {
  const raw = { hospital_id: ' 00A-12 34 ', selected: true }
  const skipped = { hospital_id: '=00B-0042', selected: false }
  const result = registrationSelection([raw, skipped])
  assert.equal(result.rows[0], raw)
  assert.equal(result.rows[0].hospital_id, ' 00A-12 34 ')
})

test('server error positions map to the selected request, leaving failed rows to correct', () => {
  const rows = [{ selected: false }, { selected: true }, { selected: true }]
  const submitted = registrationSelection(rows).rows
  assert.deepEqual(remainingDraftRows(rows, submitted, [], [{ row: 2 }]), [rows[0], rows[2]])
})

test('unselected, invalid and failed rows remain in preview order', () => {
  const rows = [{ selected: true }, { selected: false }, { selected: true }, { selected: true }]
  assert.deepEqual(remainingDraftRows(rows, [rows[2], rows[3]], [rows[0]], [{ row: 2 }]),
    [rows[0], rows[1], rows[3]])
  assert.deepEqual(remainingDraftRows(rows, [rows[0], rows[2], rows[3]], [], []), [rows[1]])
})

test('registering one case preserves every other imported row and its edits', () => {
  const rows = [{ selected: false, hospital_id: ' A-01  8 ' }, { selected: true },
    { selected: false, surgery_name: '已补充的手术名称' }]
  const remaining = remainingDraftRows(rows, [rows[1]], [])
  assert.deepEqual(remaining, [rows[0], rows[2]])
  assert.equal(remaining[0], rows[0])
  assert.equal(remaining[1].surgery_name, '已补充的手术名称')
})

test('an empty preview submits nothing', () => {
  assert.deepEqual(registrationSelection([]), { rows: [], checkedCount: 0 })
})

test('rows without an explicit checked state cannot be registered', () => {
  const checked = { name: '合成患者甲', selected: true }
  const rows = [{}, { selected: null }, { selected: 1 }, { selected: 'true' }, checked]
  assert.deepEqual(registrationSelection(rows), { rows: [checked], checkedCount: 1 })
})
