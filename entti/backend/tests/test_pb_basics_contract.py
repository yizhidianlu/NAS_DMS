"""Actual PB export endpoint output; every patient and staff row is synthetic."""
from pathlib import Path
import hashlib
from app.services.preop_import import parse_workbook
from tests.test_automatic_handoff import keyless_portal
from tests.test_portal import save, exported

SAMPLE=Path(__file__).parent/'fixtures/pb_preop_basics_synthetic.xlsx'
SHA='678791c4689ebc45455d53bea4506aa293712be2e31bac42262f628bf67ea5c7'
DAY='2031-03-12'

def test_actual_pb_export_contract_and_raw_identifiers():
    data=SAMPLE.read_bytes();assert hashlib.sha256(data).hexdigest()==SHA
    result=parse_workbook(data)
    assert len(result['rows'])==5 and result['dates_found']==[DAY]
    rows={r['hospital_id']:r for r in result['rows']}
    assert rows['00001234']['prefill']==dict(age=56,sex='female',height_cm=162,weight_kg=69,diagnosis='合成诊断甲')
    assert rows['A001-23']['prefill']==dict(age=40,sex='male')
    assert rows[' 00005678 ']['prefill']==dict(sex='female',height_cm=65,weight_kg=7.5)
    assert rows['=001']['prefill']==dict(sex='male')
    assert rows['住院-合成']['prefill']==dict(sex='female',diagnosis='=合成文本')
    assert all(r['room']=='E05' for r in rows.values())
    for key in [' 00005678 ','=001','住院-合成']:
        assert any('年龄' in n and '核对' in n for n in rows[key]['notes'])

def test_actual_pb_export_selection_and_full_roundtrip(client,keyless_portal):
    r=client.post('/api/schedule/import',params=dict(date=DAY),content=SAMPLE.read_bytes())
    assert r.status_code==200,r.text
    rows=r.json()['rows']
    for row in rows:
        row.pop('site');row['selected']=row['hospital_id'] in ['00001234',' 00005678 ']
    assert client.put('/api/schedule/draft',params=dict(date=DAY),json=dict(revision=0,rows=rows)).status_code==200
    r=client.post('/api/schedule/draft/register',params=dict(date=DAY),json=dict(revision=1,indices=[0,2]))
    assert r.status_code==201 and r.json()['created']==2 and not r.json()['errors']
    pending=client.get('/api/schedule/draft',params=dict(date=DAY)).json()['rows']
    assert len(pending)==3 and all(not row['selected'] for row in pending)
    packet=client.post('/api/portal/export',params=dict(date=DAY)).json()
    assert keyless_portal.post('/portal-api/import',json=packet).status_code==200
    cases=keyless_portal.get('/portal-api/cases',params=dict(date=DAY)).json()
    assert len(cases)==2
    for row in cases:
        if row['info']['hospital_id']=='00001234':
            assert row['answers']['age']==56 and row['answers']['height_cm']==162
            saved=save(keyless_portal,row,age=57)
        else:
            assert row['info']['hospital_id']==' 00005678 '
            assert 'age' not in row['answers'] and row['answers']['weight_kg']==7.5
            saved=save(keyless_portal,row,age=0.5)
        returned=exported(keyless_portal,saved)
        result=client.post('/api/portal/import',json=returned).json()
        assert result['imported']==1 and not result['errors'],result
        detail=client.get('/api/cases/'+str(result['items'][0]['case_id'])).json()
        assert detail['form']==saved['answers']
        assert detail['hospital_id']==row['info']['hospital_id']
        assert client.post('/api/portal/import',json=returned).json()['duplicates']==1
