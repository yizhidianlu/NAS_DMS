"""Synthetic coverage for the additional tool, existing DBs and file handoff."""
import datetime as dt

import pytest
from sqlalchemy import delete

from app.db import SessionLocal, init_db
from app.models import Dictionary
from app.services import form_schema as fs
from app.services.portal_protocol import pack_transfer
from tests.test_api import healthy_form, make_case
from tests.test_automatic_handoff import assignment, keyless_portal
from tests.test_portal import save, exported


@pytest.mark.parametrize('tools', [['laryngeal_mask'], ['flexible', 'laryngeal_mask']])
def test_save_reload_search_statistics_and_deselect(client, tools):
    case = make_case(client)
    result = client.put(f'/api/cases/{case["id"]}', json=healthy_form(tool=tools))
    assert result.status_code == 200, result.text
    assert result.json()['errors'] == []
    assert client.get(f'/api/cases/{case["id"]}').json()['tools'] == tools
    assert client.get('/api/cases', params={'tool': 'laryngeal_mask'}).json()['total'] == 1
    day = dt.date.today().isoformat()
    dashboard = client.get('/api/stats/dashboard', params={'date_from': day, 'date_to': day}).json()
    assert dashboard['totals']['cases'] == 1
    counts = {r['key']: r['count'] for r in dashboard['distributions']['tools']}
    assert counts == {t: 1 for t in tools}
    report = client.get('/api/stats/weekly-report', params={'week_of': day}).json()
    assert report['by_tool']['laryngeal_mask'] == 1
    assert client.put(f'/api/cases/{case["id"]}', json=healthy_form(tool=['flexible'])).status_code == 200
    assert client.get('/api/cases', params={'tool': 'laryngeal_mask'}).json()['total'] == 0


def test_upgrade_adds_dictionary_once_without_changing_existing_answer(client):
    case = make_case(client)
    client.put(f'/api/cases/{case["id"]}', json=healthy_form(tool='ue_vl'))
    with SessionLocal() as db:
        db.execute(delete(Dictionary).where(Dictionary.type == 'tool', Dictionary.key == 'laryngeal_mask'))
        db.commit()
    init_db()
    init_db()
    tools = client.get('/api/dicts', params={'type': 'tool'}).json()['tool']
    assert len(tools) == 8
    assert tools[-1]['key'] == 'laryngeal_mask' and tools[-1]['value'] == '喉罩'
    assert client.get(f'/api/cases/{case["id"]}').json()['form']['tool'] == 'ue_vl'


def test_tool_does_not_alter_clinical_scores_or_default_selection(client):
    baseline = fs.compute_case(healthy_form())
    changed = fs.compute_case(healthy_form(tool=['laryngeal_mask']))
    assert changed['scores'] == baseline['scores']
    assert changed['severity'] == baseline['severity']
    field = next(s for s in client.get('/api/form/schema').json()['sections'] if s['id'] == 'tool')['fields'][0]
    assert field['type'] == 'checkbox_multi' and not field.get('default')
    assert field['options'][-1] == {'value': 'laryngeal_mask', 'label': '喉罩'}


@pytest.mark.parametrize('version', ['9.16-r2', '9.16-r3', '9.16-r4', '9.16-r5'])
def test_legacy_assignment_new_option_roundtrip(client, keyless_portal, version):
    rows, packet = assignment(client, keyless_portal)
    packet['payload']['form_version'] = version
    response = keyless_portal.post('/portal-api/import', json=pack_transfer(packet['payload']))
    assert response.status_code == 200, response.text
    tools = ['flexible', 'laryngeal_mask']
    saved = save(keyless_portal, rows[0], **healthy_form(**rows[0]['answers'], tool=tools))
    returned = exported(keyless_portal, saved)
    assert returned['payload']['form_version'] == '9.16-r10'
    result = client.post('/api/portal/import', json=returned).json()
    assert result['imported'] == 1 and not result['errors'], result
    detail = client.get('/api/cases/' + str(result['items'][0]['case_id'])).json()
    assert detail['tools'] == detail['form']['tool'] == tools
    assert client.post('/api/portal/import', json=returned).json()['duplicates'] == 1
