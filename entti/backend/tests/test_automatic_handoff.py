"""Zero-configuration transfers, using synthetic data and isolated databases."""
import copy
import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.db import SessionLocal
from app.models import PortalIdentity
from app.services.portal_protocol import AUTO_PROTOCOL, pack_transfer, sign_transfer_row
from tests.test_api import healthy_form
from tests.test_portal import portal, assign as legacy_assign, save, exported, portal_app, set_account

DAY='2031-05-25'

@pytest.fixture
def keyless_portal(tmp_path,monkeypatch):
    monkeypatch.setenv('PORTAL_DATA',str(tmp_path/'keyless-portal'))
    monkeypatch.setenv('PORTAL_ORIGIN','http://testserver')
    monkeypatch.delenv('ENTTI_PORTAL_KEY',raising=False)
    monkeypatch.delenv('ENTTI_PORTAL_SITE_ID',raising=False)
    set_account('department','合成共享入口','synthetic-auto-password')
    with TestClient(portal_app) as p:
        p.headers['Origin']='http://testserver'
        response=p.post('/portal-api/login',json=dict(display_name='合成医生',password='synthetic-auto-password'))
        assert response.status_code==200
        p.headers['X-CSRF-Token']=response.json()['csrf']
        yield p

def assignment(client,portal,count=1):
    rows=[dict(date=DAY,name='合成免配对'+str(i),hospital_id=f' SYN-{i}  a ',room='E01',first_line='合成一线') for i in range(count)]
    assert client.post('/api/schedule',json=rows).status_code==201
    r=client.post('/api/portal/export',params={'date':DAY});assert r.status_code==200,r.text
    packet=r.json();assert packet['payload']['protocol']==AUTO_PROTOCOL
    r=portal.post('/portal-api/import',json=packet);assert r.status_code==200,r.text
    return portal.get('/portal-api/cases',params={'date':DAY}).json(),packet

def filled(client,portal):
    rows,packet=assignment(client,portal)
    answers=healthy_form(**rows[0]['answers']);answers.update(has_airway_disease=True,airway_disease=['subglottic_mass'])
    saved=save(portal,rows[0],**answers)
    return exported(portal,saved),packet

def test_no_environment_pairing_roundtrip(client,keyless_portal):
    status=client.get('/api/portal/status').json()
    assert status['enabled'] and not status['pairing_required']
    packet,assignment_packet=filled(client,keyless_portal)
    token=assignment_packet['payload']['rows'][0]['capability']
    assert token not in json.dumps(packet) and 'capability' not in json.dumps(packet)
    result=client.post('/api/portal/import',json=packet).json()
    assert result['imported']==1 and not result['errors'],result
    case=client.get('/api/cases/'+str(result['items'][0]['case_id'])).json()
    assert case['hospital_id']==' SYN-0  a '
    assert case['form']['airway_disease']==['subglottic_mass']
    assert case['severity']['summary']['pathology']=='moderate'
    again=client.post('/api/portal/import',json=packet).json()
    assert again['duplicates']==1 and again['imported']==0 and not again['errors']
    # Re-saving unchanged answers must also acknowledge the already matching NAS state.
    current=client.post('/api/portal/export',params={'date':DAY}).json()
    assert keyless_portal.post('/portal-api/import',json=current).status_code==200
    row=keyless_portal.get('/portal-api/cases',params={'date':DAY}).json()[0]
    assert not row['dirty']
    save(keyless_portal,row,**row['answers'])
    assert keyless_portal.post('/portal-api/import',json=current).status_code==200
    assert not keyless_portal.get('/portal-api/cases',params={'date':DAY}).json()[0]['dirty']

@pytest.mark.parametrize('change',['answers','base','id','site','revision','form_version'])
def test_recomputed_checksum_does_not_allow_return_tampering(client,keyless_portal,change):
    packet,_=filled(client,keyless_portal)
    payload=copy.deepcopy(packet['payload']);row=payload['rows'][0]
    if change=='answers':row['answers']['age']=99
    elif change=='form_version':payload['form_version']='9.16-r2'
    elif change=='revision':row['revision']+=1
    else:row[change]='foreign-value-1234567890'
    result=client.post('/api/portal/import',json=pack_transfer(payload)).json()
    assert result['imported']==0 and len(result['errors'])==1,result
    assert client.get('/api/cases').json()['total']==0

def test_two_cases_cannot_exchange_return_credentials(client,keyless_portal):
    rows,packet=assignment(client,keyless_portal,count=2)
    saved=save(keyless_portal,rows[0],age=44)
    returned=exported(keyless_portal,saved)['payload']
    token=next(r['capability'] for r in packet['payload']['rows'] if r['id']!=saved['id'])
    row=returned['rows'][0];row.pop('signature')
    returned['rows'][0]=sign_transfer_row(row,token,returned['form_version'])
    result=client.post('/api/portal/import',json=pack_transfer(returned)).json()
    assert result['imported']==0 and result['errors']

def test_export_identity_and_tokens_are_stable_across_sessions(client,keyless_portal):
    _,packet=assignment(client,keyless_portal)
    with SessionLocal() as s:
        identity=s.get(PortalIdentity,1);site,secret=identity.site,identity.secret
    assert secret not in json.dumps(packet)
    second=client.post('/api/portal/export',params={'date':DAY}).json()
    assert second['payload']['site']==site
    assert second['payload']['rows']==packet['payload']['rows']

def test_concurrent_first_export_has_one_identity(client,keyless_portal):
    client.post('/api/schedule',json=[dict(date=DAY,name='合成并发',first_line='合成一线')])
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses=list(pool.map(lambda _:client.post('/api/portal/export',params={'date':DAY}),range(4)))
    assert all(r.status_code==200 for r in responses)
    assert len({r.json()['payload']['site'] for r in responses})==1
    with SessionLocal() as s:assert len(s.scalars(select(PortalIdentity)).all())==1

def test_credentials_are_not_in_page_api(client,keyless_portal):
    rows,packet=assignment(client,keyless_portal)
    token=packet['payload']['rows'][0]['capability']
    assert 'transfer' not in rows[0] and 'capability' not in rows[0]
    assert token not in json.dumps(rows)

def test_keyless_website_keeps_login_and_origin_checks(client,keyless_portal):
    with TestClient(portal_app) as anonymous:
        assert anonymous.get('/portal-api/schema').status_code==401
    assert keyless_portal.post('/portal-api/export',json={'ids':['x']},headers={'Origin':'https://other.invalid'}).status_code==403

@pytest.mark.parametrize('problem',['capability','checksum','revoked','info'])
def test_bad_assignments_fail_without_modifying_portal(client,keyless_portal,problem):
    _,packet=assignment(client,keyless_portal)
    payload=copy.deepcopy(packet['payload']);row=payload['rows'][0]
    if problem=='capability':row['capability']='not-valid'
    elif problem=='revoked':row['revoked']=True
    elif problem=='info':row['info']=[]
    damaged=pack_transfer(payload)
    if problem=='checksum':damaged['checksum']='0'*64
    r=keyless_portal.post('/portal-api/import',json=damaged)
    assert r.status_code==400,r.text
    assert len(keyless_portal.get('/portal-api/cases',params={'date':DAY}).json())==1

def test_legacy_saved_draft_upgrades_without_loss(client,portal,monkeypatch):
    row,_=legacy_assign(client,portal)
    save(portal,row,age=43)
    packet=client.post('/api/portal/export',params={'date':'2031-03-12'}).json()
    monkeypatch.delenv('ENTTI_PORTAL_KEY',raising=False);monkeypatch.delenv('ENTTI_PORTAL_SITE_ID',raising=False)
    assert portal.post('/portal-api/import',json=packet).status_code==200
    row=portal.get('/portal-api/cases',params={'date':'2031-03-12'}).json()[0]
    assert row['answers']['age']==43 and row['dirty']
    returned=exported(portal,row)
    assert returned['payload']['protocol']==AUTO_PROTOCOL
    result=client.post('/api/portal/import',json=returned).json()
    assert result['imported']==1 and not result['errors']

def test_registration_edit_and_deletion_still_block_old_returns(client,keyless_portal):
    packet,_=filled(client,keyless_portal)
    registered=client.get('/api/schedule',params={'date':DAY}).json()[0]
    assert client.delete('/api/schedule/'+str(registered['id'])).status_code==200
    result=client.post('/api/portal/import',json=packet).json()
    assert result['imported']==0 and result['errors']
