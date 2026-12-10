"""Offline NAS -> website -> NAS file handoff; synthetic data only."""
import copy
import urllib.request
from fastapi.testclient import TestClient
from tests.test_portal import portal, DAY, save, exported
from portal.app import app

def register(client):
    response = client.post('/api/schedule', json=[dict(name='合成离线甲', hospital_id=' =A-00  12 ',
        date=DAY, room='E05', first_line='合成一线')])
    assert response.status_code == 201

def transfer(client, portal):
    register(client)
    response = client.post('/api/portal/export',params={'date':DAY})
    assert response.status_code == 200, response.text
    packet = response.json()
    assert len(packet['payload']['rows']) == 1
    imported = portal.post('/portal-api/import',json=packet)
    assert imported.status_code == 200, imported.text
    assert imported.json()['dates'] == [DAY]
    return portal.get('/portal-api/cases',params={'date':DAY}).json()[0], packet

def test_offline_roundtrip_with_outbound_network_forbidden(client, portal, monkeypatch):
    def forbidden(*args, **kwargs): raise AssertionError('NAS must never connect to the Internet')
    monkeypatch.setattr(urllib.request,'build_opener',forbidden)
    monkeypatch.setattr(urllib.request,'urlopen',forbidden)
    row, packet = transfer(client,portal)
    row = save(portal,row,age=51)
    result = client.post('/api/portal/import',json=exported(portal,row)).json()
    assert result['imported'] == 1 and not result['errors']
    case = client.get('/api/cases/'+str(result['items'][0]['case_id'])).json()
    assert case['hospital_id'] == ' =A-00  12 ' and case['form']['age'] == 51
    confirmed = client.post('/api/portal/export',params={'date':DAY}).json()
    assert portal.post('/portal-api/import',json=confirmed).status_code == 200
    current = portal.get('/portal-api/cases',params={'date':DAY}).json()[0]
    assert not current['dirty'] and current['answers']['age'] == 51

def test_repeat_assignment_preserves_web_draft(client,portal):
    row, packet = transfer(client,portal)
    save(portal,row,age=51)
    assert portal.post('/portal-api/import',json=packet).status_code == 200
    assert portal.get('/portal-api/cases',params={'date':DAY}).json()[0]['answers']['age'] == 51

def test_manual_import_requires_login_csrf_and_valid_signature(client,portal):
    row, packet = transfer(client,portal)
    with TestClient(app) as anon:
        assert anon.post('/portal-api/import',json=packet,headers={'Origin':'http://testserver'}).status_code == 401
    assert portal.post('/portal-api/import',json=packet,headers={'X-CSRF-Token':''}).status_code == 403
    bad=copy.deepcopy(packet);bad['payload']['rows'][0]['answers']['age']=99
    assert portal.post('/portal-api/import',json=bad).status_code == 400
    assert portal.post('/portal-api/sync',json=packet).status_code == 404

def test_export_only_registered_day_and_empty_rejected(client,portal):
    register(client)
    client.post('/api/schedule',json=[dict(name='合成另一日',date='2031-03-13',first_line='合成一线')])
    packet=client.post('/api/portal/export',params={'date':DAY}).json()
    assert [r['info']['name'] for r in packet['payload']['rows']] == ['合成离线甲']
    assert client.post('/api/portal/export',params={'date':'2031-03-14'}).status_code == 400

def test_return_file_cannot_be_imported_as_assignment(client,portal):
    row,_=transfer(client,portal)
    row=save(portal,row,age=51)
    assert portal.post('/portal-api/import',json=exported(portal,row)).status_code == 400
