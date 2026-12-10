"""PB's actual synthetic download after the raw-identifier export change.

No production data or newly generated workbooks are used.
"""
import hashlib
from pathlib import Path

from openpyxl import load_workbook

from tests.test_pb_export_contract import DAY, load

SAMPLE = Path(__file__).parent/'fixtures'/'pb_preop_raw_identifiers_synthetic.xlsx'


def load_raw(client):
    r = client.post('/api/schedule/import',params={'date':DAY,'filename':SAMPLE.name},
                    content=SAMPLE.read_bytes(),headers={'Content-Type':'application/octet-stream'})
    assert r.status_code == 200, r.text
    return r.json()


def test_raw_identifiers_are_preserved_without_losing_or_duplicating_patients(client):
    assert hashlib.sha256(SAMPLE.read_bytes()).hexdigest() == '8d61e91f5c99fca2fae7c668f673f3b9fc38f020cb4775cc97a8d0506cfffbac'
    wb = load_workbook(SAMPLE,read_only=True,data_only=False)
    try:
        assert [wb.active[c].value for c in ('E2','E3')] == [' 00A-12 34 ','=00B-0042']
        assert all(wb.active[c].data_type == 's' for c in ('E2','E3'))
    finally:
        wb.close()
    draft = load_raw(client)
    assert draft['stats']['imported'] == 2
    assert [r['name'] for r in draft['rows']] == ['合成患者甲','合成患者乙']
    identifiers = [' 00A-12 34 ','=00B-0042']
    for row,raw_id in zip(draft['rows'],identifiers):
        assert row['hospital_id'] == raw_id
        assert not any('不是纯数字' in note for note in row['notes'])
    payload = [dict(r,date=DAY) for r in draft['rows']]
    for _ in range(2):
        r = client.post('/api/schedule',json=payload)
        assert r.status_code == 201, r.text
        assert r.json()['errors'] == []
    saved = client.get('/api/schedule',params={'date':DAY}).json()
    assert len(saved) == 2 and [r['hospital_id'] for r in saved] == identifiers


def test_raw_export_backfills_existing_schedule_and_case_without_trimming(client):
    numeric_rows = load(client)['rows']
    assert client.post('/api/schedule',json=[dict(r,date=DAY,hospital_id=None) for r in numeric_rows]).status_code == 201
    before = client.get('/api/schedule',params={'date':DAY}).json()
    cases = []
    for row in before:
        r = client.post('/api/cases',json={**row,'schedule_id':row['id'],'surgery_date':DAY})
        assert r.status_code == 201, r.text
        cases.append(r.json())
    raw = load_raw(client)
    assert raw['stats']['registered'] == 2
    r = client.post('/api/schedule',json=[dict(row,date=DAY) for row in raw['rows']])
    assert r.status_code == 201 and r.json()['errors'] == []
    after = client.get('/api/schedule',params={'date':DAY}).json()
    assert [r['id'] for r in after] == [r['id'] for r in before]
    identifiers = [' 00A-12 34 ','=00B-0042']
    assert [r['hospital_id'] for r in after] == identifiers
    for case,identifier in zip(cases,identifiers):
        assert client.get('/api/cases/%s' % case['id']).json()['hospital_id'] == identifier
    assert load_raw(client)['stats']['registered'] == 2
