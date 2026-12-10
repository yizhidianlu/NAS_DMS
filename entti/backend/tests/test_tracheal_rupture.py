"""Department-confirmed moderate option and synthetic offline form round trips."""
import pytest
from app.services.form_schema import compute_case, validate
from app.services.portal_protocol import check_answers, pack_transfer
from tests.test_api import healthy_form
from tests.test_automatic_handoff import keyless_portal, assignment
from tests.test_portal import save, exported


def test_tracheal_rupture_is_valid_and_rates_moderate_pathology():
    answers = healthy_form(has_airway_disease=True, airway_disease=['tracheal_rupture'])
    assert check_answers(answers) == answers and validate(answers) == []
    result = compute_case(answers)
    assert result['errors'] == []
    assert result['severity'] == dict(anatomy='none', pathology='moderate', physiology='none')
    assert result['severity_detail']['pathology'] == [dict(label='气管破裂', severity='moderate')]
    assert result['scores']['suggested_grade']['grade'] == '2A'


def test_tracheal_rupture_combines_with_existing_moderate_option():
    result = compute_case(healthy_form(has_airway_disease=True,
                                      airway_disease=['tracheal_rupture', 'subglottic_mass']))
    assert result['severity']['pathology'] == 'moderate'
    assert result['scores']['suggested_grade']['grade'] == '2A'


def test_tracheal_rupture_does_not_lower_a_severe_finding():
    result = compute_case(healthy_form(has_airway_disease=True,
        airway_disease=['tracheal_rupture', 'tracheal_stenosis'], tracheal_stenosis_grade='gt50'))
    assert result['severity']['pathology'] == 'severe'
    assert result['scores']['suggested_grade']['grade'] == '3'


@pytest.mark.parametrize('cleared', [dict(has_airway_disease=False, airway_disease=['tracheal_rupture']),
                                   dict(has_airway_disease=True, airway_disease=[])])
def test_cleared_tracheal_rupture_no_longer_affects_scores(cleared):
    baseline = compute_case(healthy_form())
    result = compute_case(healthy_form(**cleared))
    assert result['severity'] == baseline['severity']
    assert result['scores'] == baseline['scores']


@pytest.mark.parametrize('assignment_version', ['9.16-r2', '9.16-r3', '9.16-r4'])
def test_old_assignment_to_new_option_roundtrip(client, keyless_portal, assignment_version):
    rows, packet = assignment(client, keyless_portal)
    packet['payload']['form_version'] = assignment_version
    response = keyless_portal.post('/portal-api/import', json=pack_transfer(packet['payload']))
    assert response.status_code == 200, response.text
    answers = healthy_form(**rows[0]['answers'])
    answers.update(has_airway_disease=True, airway_disease=['tracheal_rupture'])
    saved = save(keyless_portal, rows[0], **answers)
    reloaded = keyless_portal.get('/portal-api/cases', params={'date': rows[0]['info']['surgery_date']}).json()[0]
    assert reloaded['answers']['airway_disease'] == ['tracheal_rupture']
    returned = exported(keyless_portal, saved)
    assert returned['payload']['form_version'] == '9.16-r10'
    result = client.post('/api/portal/import', json=returned).json()
    assert result['imported'] == 1 and not result['errors'], result
    detail = client.get('/api/cases/' + str(result['items'][0]['case_id'])).json()
    assert detail['form']['airway_disease'] == ['tracheal_rupture']
    assert detail['severity']['summary']['pathology'] == 'moderate'
    assert detail['scores'] == saved['computed']['scores']
    assert detail['hospital_id'] == rows[0]['info']['hospital_id']
    again = client.post('/api/portal/import', json=returned).json()
    assert again['duplicates'] == 1 and again['imported'] == 0 and not again['errors']
