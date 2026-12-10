"""Synthetic-only round trips across the actual portal and NAS APIs."""
import copy
import json
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from portal.app import app as portal_app, set_account
from app.db import SessionLocal
from app.models import PortalLink, Schedule
from app.services import portal_bridge as bridge
from app.services.portal_protocol import PROTOCOL, check_answers, digest, parse_file, seal
from app.services.form_schema import load_schema

KEY = 'synthetic-pairing-key-never-for-production-0123456789'
SITE = 'synthetic-nas-site-0001'
DAY = '2031-03-12'


@pytest.fixture
def portal(tmp_path, monkeypatch):
    monkeypatch.setenv('PORTAL_DATA', str(tmp_path / 'portal'))
    monkeypatch.setenv('PORTAL_ORIGIN', 'http://testserver')
    monkeypatch.setenv('ENTTI_PORTAL_KEY', KEY)
    monkeypatch.setenv('ENTTI_PORTAL_SITE_ID', SITE)
    monkeypatch.setenv('ENTTI_PORTAL_URL', 'https://portal.invalid')
    monkeypatch.setenv('ENTTI_PORTAL_ENABLED', '1')
    set_account('department', '科室共享入口', 'synthetic-password-2031')
    with TestClient(portal_app) as p:
        p.headers['Origin'] = 'http://testserver'
        r = p.post('/portal-api/login', json={'display_name':'合成测试医生', 'password':'synthetic-password-2031'})
        assert r.status_code == 200, r.text
        p.headers['X-CSRF-Token'] = r.json()['csrf']
        yield p


def assign(client, portal, identifier=' 00A-12  34 '):
    r = client.post('/api/schedule', json=[dict(name='合成患者甲', hospital_id=identifier,
                      date=DAY, room='E05', first_line='合成一线', surgery_name='合成手术')])
    assert r.status_code == 201, r.text
    with SessionLocal() as db:
        link = db.scalar(select(PortalLink))
        item = dict(id=link.id, base=link.base_hash, **link.snapshot)
    packet = seal(dict(protocol=PROTOCOL, kind='assignment', site=SITE,
                       form_version=load_schema()['version'], rows=[item]), KEY)
    r = portal.post('/portal-api/import', json=packet)
    assert r.status_code == 200, r.text
    return portal.get('/portal-api/cases', params={'date': DAY}).json()[0], packet


def save(portal, row, **patch):
    answers = dict(row['answers'], **patch)
    r = portal.put('/portal-api/cases/' + row['id'], json=dict(answers=answers, revision=row['revision']))
    assert r.status_code == 200, r.text
    return r.json()


def exported(portal, row):
    r = portal.post('/portal-api/export', json={'ids': [row['id']]})
    assert r.status_code == 200, r.text
    return r.json()


def test_roundtrip_raw_ids_and_repeat_import_are_idempotent(client, portal):
    row, packet = assign(client, portal)
    row = save(portal, row, age=42, sex='male', attempts=2, ids_n1=1)
    packet = exported(portal, row)
    r = client.post('/api/portal/import', json=packet)
    assert r.status_code == 200, r.text
    assert r.json()['imported'] == 1 and not r.json()['errors'], r.text
    case = client.get('/api/cases').json()['items'][0]
    detail = client.get('/api/cases/' + str(case['id'])).json()
    assert detail['hospital_id'] == detail['form']['hospital_id'] == ' 00A-12  34 '
    assert detail['form']['age'] == 42 and detail['attempts'] == 2
    again = client.post('/api/portal/import', json=packet).json()
    assert again['duplicates'] == 1 and again['imported'] == 0 and not again['errors']
    assert client.get('/api/cases').json()['total'] == 1


def test_csrf_and_origin_and_login_enforced(portal):
    with TestClient(portal_app) as anonymous:
        assert anonymous.get('/portal-api/cases', params={'date': DAY}).status_code == 401
        assert anonymous.get('/portal-api/schema').status_code == 401
    assert portal.post('/portal-api/export', json={'ids':['x']}, headers={'Origin':'https://other.invalid'}).status_code == 403
    assert portal.post('/portal-api/export', json={'ids':['x']}, headers={'X-CSRF-Token':''}).status_code == 403
    assert 'no-store' in portal.get('/portal-api/session').headers['cache-control']


def test_two_devices_cannot_silently_overwrite(client, portal):
    row, _ = assign(client, portal)
    saved = save(portal, row, age=42)
    r = portal.put('/portal-api/cases/' + row['id'], json={'revision': row['revision'], 'answers': dict(row['answers'], age=55)})
    assert r.status_code == 409
    assert portal.get('/portal-api/cases', params={'date':DAY}).json()[0]['answers']['age'] == 42


def test_tampered_download_and_other_nas_are_rejected(client, portal):
    row, _ = assign(client, portal)
    row = save(portal, row, age=42)
    packet = exported(portal, row)
    tampered = copy.deepcopy(packet)
    tampered['payload']['rows'][0]['answers']['age'] = 56
    assert client.post('/api/portal/import', json=tampered).status_code == 400
    foreign = dict(packet['payload'], site='another-nas-site-0002')
    assert client.post('/api/portal/import', json=seal(foreign, KEY)).status_code == 400
    assert client.get('/api/cases').json()['total'] == 0


def test_nas_edit_causes_conflict_and_retains_local_record(client, portal):
    row, _ = assign(client, portal)
    row = save(portal, row, age=42)
    packet = exported(portal, row)
    schedule = client.get('/api/schedule', params={'date': DAY}).json()[0]
    assert client.put('/api/schedule/' + str(schedule['id']), json=dict(schedule, surgery_name='合成修改术式')).status_code == 200
    result = client.post('/api/portal/import', json=packet).json()
    assert result['imported'] == 0 and len(result['errors']) == 1
    assert client.get('/api/cases').json()['total'] == 0


def test_same_assignment_retry_preserves_draft(client, portal):
    row, packet = assign(client, portal)
    save(portal, row, age=43)
    assert portal.post('/portal-api/import', json=packet).status_code == 200
    current = portal.get('/portal-api/cases', params={'date': DAY}).json()[0]
    assert current['answers']['age'] == 43 and current['dirty']
    different = copy.deepcopy(packet['payload'])
    item = different['rows'][0]
    item['info']['room'] = 'E06'
    item['base'] = digest({k:item[k] for k in ('info', 'answers', 'case_id', 'pinyin_locked')})
    assert portal.post('/portal-api/import', json=seal(different, KEY)).status_code == 409


def test_ack_after_import_rebases_without_losing_answers(client, portal):
    row, _ = assign(client, portal)
    row = save(portal, row, age=42)
    result = client.post('/api/portal/import', json=exported(portal, row)).json()
    assert result['imported'] == 1, result
    with SessionLocal() as db:
        link = db.scalar(select(PortalLink))
        assert link.pending
        item = dict(id=link.id, base=link.base_hash, **link.snapshot)
    packet = seal(dict(protocol=PROTOCOL, kind='assignment', site=SITE,
                       form_version=load_schema()['version'], rows=[item]), KEY)
    assert portal.post('/portal-api/import', json=packet).status_code == 200
    current = portal.get('/portal-api/cases', params={'date': DAY}).json()[0]
    assert not current['dirty'] and current['answers']['age'] == 42


@pytest.mark.parametrize('bad', [{'attempts':'abc'}, {'attempts':1.5}, {'ids_n1':{}}, {'age':float('nan')},
    {'hospital_id':123}, {'extra_field':'x'}, {'tve_lesions':[]}, {'sex':'unknown'}, {'special_history':['bad']}])
def test_invalid_shapes_never_reach_scoring(bad):
    with pytest.raises((ValueError, TypeError)):
        check_answers(bad)


def test_missing_id_can_be_filled_preserving_spaces(client, portal):
    row, _ = assign(client, portal, None)
    row = save(portal, row, hospital_id=' =New-007  ')
    result = client.post('/api/portal/import', json=exported(portal, row)).json()
    assert result['imported'] == 1, result
    assert client.get('/api/cases').json()['items'][0]['hospital_id'] == ' =New-007  '


def test_deleted_registration_is_not_recreated(client, portal):
    row, _ = assign(client, portal)
    row = save(portal, row, age=42)
    schedule = client.get('/api/schedule', params={'date':DAY}).json()[0]
    assert client.delete('/api/schedule/' + str(schedule['id'])).status_code == 200
    result = client.post('/api/portal/import', json=exported(portal, row)).json()
    assert result['imported'] == 0 and len(result['errors']) == 1


def test_duplicate_json_keys_rejected():
    with pytest.raises(ValueError):
        parse_file(b'{"a":1,"a":2}')


def test_no_pairing_needed_for_registration_and_export(client, monkeypatch):
    monkeypatch.delenv('ENTTI_PORTAL_ENABLED', raising=False)
    monkeypatch.delenv('ENTTI_PORTAL_KEY',raising=False)
    monkeypatch.delenv('ENTTI_PORTAL_SITE_ID',raising=False)
    assert client.get('/api/portal/status').json()['enabled']
    r = client.post('/api/schedule', json=[dict(name='合成患者乙',date=DAY,first_line='合成一线')])
    assert r.status_code == 201 and r.json()['created'] == 1
    assert client.post('/api/portal/export', params={'date':DAY}).status_code == 200


def test_complete_form_scores_match_nas(client, portal):
    from tests.test_api import healthy_form
    row, _ = assign(client, portal)
    answers = healthy_form(**row['answers'])
    saved = save(portal, row, **answers)
    assert saved['computed']['errors'] == []
    imported = client.post('/api/portal/import', json=exported(portal, saved)).json()
    assert imported['imported'] == 1 and not imported['errors'], imported
    case = client.get('/api/cases/' + str(imported['items'][0]['case_id'])).json()
    assert case['scores'] == saved['computed']['scores']


def test_subglottic_mass_roundtrip_and_repeat_import(client, portal):
    from tests.test_api import healthy_form
    row,_=assign(client,portal)
    answers=healthy_form(**row['answers'])
    answers.update(has_airway_disease=True,airway_disease=['subglottic_mass'])
    saved=save(portal,row,**answers)
    assert saved['computed']['severity']['pathology']=='moderate'
    assert saved['computed']['scores']['suggested_grade']['grade']=='2A'
    packet=exported(portal,saved)
    assert packet['payload']['form_version']=='9.16-r10'
    result=client.post('/api/portal/import',json=packet).json()
    assert result['imported']==1 and not result['errors']
    detail=client.get('/api/cases/'+str(result['items'][0]['case_id'])).json()
    assert detail['form']['airway_disease']==['subglottic_mass']
    assert detail['severity']['summary']['pathology']=='moderate'
    assert detail['scores']==saved['computed']['scores']
    again=client.post('/api/portal/import',json=packet).json()
    assert again['duplicates']==1 and again['imported']==0


def test_old_export_cannot_replace_a_newer_import(client, portal):
    row, _ = assign(client, portal)
    first = save(portal, row, age=40)
    old = exported(portal, first)
    newer = save(portal, first, age=50)
    imported = client.post('/api/portal/import', json=exported(portal, newer)).json()
    assert imported['imported'] == 1
    rejected = client.post('/api/portal/import', json=old).json()
    assert rejected['imported'] == 0 and len(rejected['errors']) == 1
    case = client.get('/api/cases/' + str(imported['items'][0]['case_id'])).json()
    assert case['form']['age'] == 50


def test_revoke_removes_remote_and_blocks_stale_save(client, portal):
    row, _ = assign(client, portal)
    schedule = client.get('/api/schedule', params={'date':DAY}).json()[0]
    assert client.delete('/api/schedule/' + str(schedule['id'])).status_code == 200
    with SessionLocal() as db:
        link = db.get(PortalLink, row['id'])
        assert link.schedule_id is None and not link.revoked
    packet = seal(dict(protocol=PROTOCOL, kind='assignment', site=SITE, form_version=load_schema()['version'],
                       rows=[dict(id=row['id'], revoked=True)]), KEY)
    assert portal.post('/portal-api/import', json=packet).status_code == 200
    assert portal.get('/portal-api/cases', params={'date':DAY}).json() == []
    assert portal.put('/portal-api/cases/'+row['id'], json=dict(answers=row['answers'], revision=row['revision'])).status_code == 404


def test_password_rotation_revokes_all_sessions(portal):
    set_account('department', '科室共享入口', 'new-synthetic-password-2031')
    assert portal.get('/portal-api/session').status_code == 401


def test_failed_password_attempts_are_limited(portal):
    for _ in range(10):
        assert portal.post('/portal-api/login', json=dict(display_name='合成用户',password='wrong')).status_code == 401
    assert portal.post('/portal-api/login', json=dict(display_name='合成用户',password='wrong')).status_code == 429
