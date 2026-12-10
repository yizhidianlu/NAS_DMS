"""Synthetic demographic exports across pending pool, NAS and offline portal."""
import io
import pytest
from openpyxl import Workbook
from app.services.preop_import import parse_workbook
from app.services.preop_basics import parse_basics
from tests.test_automatic_handoff import keyless_portal
from tests.test_portal import save, exported

DAY = '2031-07-08'
BASICS = dict(age=56, sex='female', height_cm=162, weight_kg=69, diagnosis='合成诊断')

def workbook(rows=None, extra=True):
    wb = Workbook(); ws = wb.active
    ws.append(['手术日期','院区','手术间','姓名','住院号','手术名称','二线','一线','备注'] +
              (['年龄','性别','身高','体重','诊断'] if extra else []))
    for row in rows or [['56岁','女','162.00cm','69.00kg','合成诊断']]:
        ws.append([DAY,'合成院区','E01','合成基础甲',' A-027  x ','合成手术','合成二线','',''] + (row if extra else []))
    stream = io.BytesIO(); wb.save(stream); return stream.getvalue()

def preview(client, data=None):
    r = client.post('/api/schedule/import', params=dict(date=DAY), content=data or workbook())
    assert r.status_code == 200, r.text
    return r.json()['rows']

def register(client):
    rows = preview(client)
    for r in rows: r.pop('site'); r['selected'] = True
    r = client.put('/api/schedule/draft',params=dict(date=DAY),json=dict(revision=0,rows=rows))
    assert r.status_code == 200, r.text
    result = client.post('/api/schedule/draft/register',params=dict(date=DAY),json=dict(revision=1,indices=[0]))
    assert result.status_code == 201, result.text
    assert not result.json()['errors']
    return client.get('/api/schedule',params=dict(date=DAY)).json()[0]

def test_optional_columns_and_units():
    assert parse_workbook(workbook())['rows'][0]['prefill'] == BASICS
    assert parse_workbook(workbook(extra=False))['rows'][0]['prefill'] == {}
    assert parse_workbook(workbook([['25','男','','','']]))['rows'][0]['prefill'] == dict(age=25,sex='male')

@pytest.mark.parametrize('key,value', [('age','6月'),('age','10天'),('age','1岁6月'),('age','121岁'),
    ('age',True),('sex','1'),('sex','不确定'),('height_cm','1.62m'),('height_cm','49cm'),
    ('weight_kg','120斤'),('weight_kg','0kg'),('weight_kg','inf'),('weight_kg','60或65')])
def test_ambiguous_invalid_values_are_not_guessed(key,value):
    notes=[]
    assert parse_basics({key:value},notes) == {}
    assert notes and '核对填写' in notes[0]

def test_conflicting_duplicate_demographics_stay_blank():
    rows = [['56岁','女','162cm','69kg',''],['57岁','女','','',''],['56岁','女','','','']]
    result = parse_workbook(workbook(rows))['rows']
    assert len(result)==1 and 'age' not in result[0]['prefill']
    assert result[0]['prefill']['height_cm']==162
    assert any('重复行' in n for n in result[0]['notes'])

def test_register_delete_return_and_reload_preserve_basics(client):
    row = register(client)
    assert row['prefill']==BASICS
    assert client.get('/api/schedule/draft',params=dict(date=DAY)).json()['rows']==[]
    assert client.delete('/api/schedule/'+str(row['id'])).status_code==200
    pending=client.get('/api/schedule/draft',params=dict(date=DAY)).json()['rows'][0]
    assert pending['prefill']==BASICS and not pending['selected']
    assert pending['hospital_id']==' A-027  x '

def test_nas_creation_and_repeat_import_preserve_manual_values(client):
    row = register(client)
    r = client.post('/api/cases',json=dict(schedule_id=row['id'],name=row['name'],
        surgery_date=DAY,hospital_id=row['hospital_id']))
    assert r.status_code==201,r.text
    case=r.json(); assert case['form']==BASICS
    answers={**case['form'], 'age':60, 'height_cm':None}
    r=client.put('/api/cases/'+str(case['id']),json=answers)
    assert r.status_code==200,r.text
    row.update(prefill={**BASICS,'age':57,'height_cm':170,'weight_kg':80})
    assert client.post('/api/schedule',json=[row]).status_code==201
    current=client.get('/api/cases/'+str(case['id'])).json()['form']
    assert current['age']==60 and current['height_cm'] is None and current['weight_kg']==69
    packet=client.post('/api/portal/export',params=dict(date=DAY)).json()
    assert packet['payload']['rows'][0]['answers']['height_cm'] is None

def test_pending_to_existing_portal_and_nas_roundtrip(client,keyless_portal):
    row=register(client)
    packet=client.post('/api/portal/export',params=dict(date=DAY)).json()
    assert keyless_portal.post('/portal-api/import',json=packet).status_code==200
    item=keyless_portal.get('/portal-api/cases',params=dict(date=DAY)).json()[0]
    assert all(item['answers'][k]==v for k,v in BASICS.items())
    saved=save(keyless_portal,item,age=60)
    # Importing the same source must not overwrite a saved doctor's correction.
    assert keyless_portal.post('/portal-api/import',json=packet).status_code==200
    again=keyless_portal.get('/portal-api/cases',params=dict(date=DAY)).json()[0]
    assert again['answers']['age']==60
    returned=exported(keyless_portal,saved)
    result=client.post('/api/portal/import',json=returned).json()
    assert result['imported']==1 and not result['errors'],result
    case=client.get('/api/cases/'+str(result['items'][0]['case_id'])).json()
    assert case['form']['age']==60 and case['form']['height_cm']==162 and case['form']['weight_kg']==69
    assert case['hospital_id']==' A-027  x '
    assert client.post('/api/portal/import',json=returned).json()['duplicates']==1

def test_only_checked_cases_export_with_optional_basics(client):
    rows=preview(client)
    for r in rows: r.pop('site'); r['selected']=True
    rows.append(dict(rows[0],name='合成未选乙',hospital_id='B-027',selected=False,prefill={}))
    assert client.put('/api/schedule/draft',params=dict(date=DAY),json=dict(revision=0,rows=rows)).status_code==200
    assert client.post('/api/schedule/draft/register',params=dict(date=DAY),json=dict(revision=1,indices=[0])).status_code==201
    packet=client.post('/api/portal/export',params=dict(date=DAY)).json()
    assert len(packet['payload']['rows'])==1 and packet['payload']['rows'][0]['answers']['age']==56
    pending=client.get('/api/schedule/draft',params=dict(date=DAY)).json()['rows']
    assert len(pending)==1 and pending[0]['name']=='合成未选乙' and pending[0]['prefill']=={}

