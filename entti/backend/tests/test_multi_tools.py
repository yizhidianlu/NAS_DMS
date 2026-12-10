import datetime as dt
import pytest
from app.services import form_schema as fs
from app.services.portal_protocol import check_answers
from app.db import SessionLocal
from app.models import Case
from tests.test_api import make_case, healthy_form
from tests.test_automatic_handoff import keyless_portal
from tests.test_portal import save, exported

TOOLS=['tuoren_vl','flexible']

@pytest.mark.parametrize('value',[TOOLS, ['ue_vl'], [], 'ue_vl'])
def test_valid_shapes_and_required(value):
    answers=healthy_form(tool=value)
    errors=fs.validate(answers)
    assert any(e['field']=='tool' for e in errors)==(value==[])
    assert check_answers(answers)==answers

@pytest.mark.parametrize('value',[['invalid'],['ue_vl','ue_vl'],[{}],42,True])
def test_invalid_tool_shapes(value):
    assert any(e['field']=='tool' for e in fs.validate(healthy_form(tool=value)))
    with pytest.raises(ValueError): check_answers(healthy_form(tool=value))


def test_save_reload_search_count_and_clear(client):
    case=make_case(client)
    r=client.put(f'/api/cases/{case["id"]}',json=healthy_form(tool=TOOLS))
    assert r.status_code==200,r.text
    assert r.json()['form']['tool']==r.json()['tools']==TOOLS
    for tool in TOOLS:
        result=client.get('/api/cases',params={'tool':tool}).json()
        assert result['total']==1 and result['items'][0]['tools']==TOOLS
    assert client.get('/api/cases',params={'tool':'ue_vl'}).json()['total']==0
    day=dt.date.today().isoformat()
    dash=client.get('/api/stats/dashboard',params={'date_from':day,'date_to':day}).json()
    assert dash['totals']['cases']==1
    counts={r['key']:r['count'] for r in dash['distributions']['tools']}
    assert counts==dict(tuoren_vl=1,flexible=1)
    assert dash['weekly']['rows'][0]['counts']==counts
    weekly=client.get('/api/stats/weekly-report',params={'week_of':day}).json()
    assert weekly['cases']==1 and all(weekly['by_tool'][t]==1 for t in TOOLS)
    series=client.get('/api/stats/weekly-tools',params={'weeks':1}).json()['series']
    assert all(next(x for x in series if x['tool']==t)['counts']==[1] for t in TOOLS)
    r=client.put(f'/api/cases/{case["id"]}',json=healthy_form(tool=[]))
    assert r.status_code==200 and r.json()['tools']==[] and r.json()['tool'] is None
    assert any(e['field']=='tool' for e in r.json()['errors'])
    for t in TOOLS: assert client.get('/api/cases',params={'tool':t}).json()['total']==0


def test_legacy_single_stays_readable(client):
    case=make_case(client)
    assert client.put(f'/api/cases/{case["id"]}',json=healthy_form(tool='ue_vl')).status_code==200
    current=client.get(f'/api/cases/{case["id"]}').json()
    assert current['tools']==['ue_vl'] and current['form']['tool']=='ue_vl'
    assert client.get('/api/cases',params={'tool':'ue_vl'}).json()['total']==1


def test_legacy_column_only_and_exact_membership(client):
    case=make_case(client)
    with SessionLocal() as db:
        row=db.get(Case,case['id']);row.form_json={};row.tool='ue_vl';db.commit()
    assert client.get('/api/cases',params={'tool':'ue_vl'}).json()['total']==1
    assert client.get(f'/api/cases/{case["id"]}').json()['tools']==['ue_vl']
    assert client.get('/api/cases',params={'tool':'vl'}).json()['total']==0


def test_multiple_tools_do_not_change_clinical_scores():
    a=fs.compute_case(healthy_form(tool='tuoren_vl'))
    b=fs.compute_case(healthy_form(tool=TOOLS))
    assert a['scores']==b['scores'] and a['severity']==b['severity']


def test_portal_multi_tool_roundtrip(client,keyless_portal):
    day='2031-08-18'
    assert client.post('/api/schedule',json=[dict(date=day,room='E03',name='合成多工具',hospital_id=' 00A-1 ',first_line='合成医生')]).status_code==201
    packet=client.post('/api/portal/export',params={'date':day}).json()
    assert packet['payload']['form_version']=='9.16-r10'
    assert keyless_portal.post('/portal-api/import',json=packet).status_code==200
    row=keyless_portal.get('/portal-api/cases',params={'date':day}).json()[0]
    saved=save(keyless_portal,row,**healthy_form(**row['answers'],tool=TOOLS))
    returned=exported(keyless_portal,saved)
    assert returned['payload']['rows'][0]['answers']['tool']==TOOLS
    r=client.post('/api/portal/import',json=returned)
    assert r.status_code==200 and r.json()['imported']==1,r.text
    case=client.get('/api/cases/'+str(r.json()['items'][0]['case_id'])).json()
    assert case['tools']==case['form']['tool']==TOOLS
    assert client.post('/api/portal/import',json=returned).json()['duplicates']==1
