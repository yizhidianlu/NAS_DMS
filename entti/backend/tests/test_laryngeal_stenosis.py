"""Exercise the new airway-disease choice through the offline handoff."""
import pytest

from app.services.form_schema import compute_case, load_schema, validate
from app.services.portal_protocol import check_answers, pack_transfer
from tests.test_api import healthy_form
from tests.test_automatic_handoff import assignment, keyless_portal
from tests.test_portal import exported, save


def test_laryngeal_stenosis_requires_a_valid_grade_only_when_selected():
    answers = healthy_form(has_airway_disease=True, airway_disease=['laryngeal_stenosis'])
    grade_key = 'laryngeal_stenosis_grade'
    assert [error['field'] for error in validate(answers)] == [grade_key]
    baseline = compute_case(healthy_form())
    for grade in ('I', 'II', 'III'):
        graded = {**answers, grade_key: grade}
        assert validate(graded) == []
        assert check_answers(graded) == graded
        computed = compute_case(graded)
        assert computed['scores'] == baseline['scores']
        assert computed['severity_detail'] == baseline['severity_detail']

    invalid = {**answers, grade_key: 'IV'}
    assert [error['field'] for error in validate(invalid)] == [grade_key]
    with pytest.raises(ValueError):
        check_answers(invalid)
    assert validate(healthy_form(has_airway_disease=False, airway_disease=[])) == []


def test_postoperative_glottic_change_can_be_recorded_without_a_grade():
    baseline = compute_case(healthy_form())
    answers = healthy_form(has_airway_disease=True, airway_disease=['postoperative_glottic_change'])
    assert check_answers(answers) == answers
    computed = compute_case(answers)
    assert computed['errors'] == []
    assert computed['severity'] == baseline['severity']
    assert computed['scores'] == baseline['scores']


def test_airway_disease_handoff_preserves_multiple_choices(client, keyless_portal):
    section = next(section for section in load_schema()['sections'] if section['id'] == 'airway_disease')
    items = {item['key']: item for item in section['fields'][0]['items']}
    assert items['laryngeal_stenosis']['label'] == '喉狭窄'
    assert items['postoperative_glottic_change']['label'] == '声门术后改变'
    assert items['tracheal_stenosis']['label'] == '主气道狭窄'

    rows, assignment_packet = assignment(client, keyless_portal)
    assignment_packet['payload']['form_version'] = '9.16-r7'
    response = keyless_portal.post('/portal-api/import', json=pack_transfer(assignment_packet['payload']))
    assert response.status_code == 200, response.text

    diseases = ['laryngeal_stenosis', 'postoperative_glottic_change', 'tracheal_stenosis']
    answers = healthy_form(**rows[0]['answers'])
    answers.update(has_airway_disease=True, airway_disease=diseases,
                   laryngeal_stenosis_grade='II', tracheal_stenosis_grade='gt50')
    saved = save(keyless_portal, rows[0], **answers)
    packet = exported(keyless_portal, saved)
    assert packet['payload']['form_version'] == '9.16-r10'
    assert packet['payload']['rows'][0]['answers']['airway_disease'] == diseases

    result = client.post('/api/portal/import', json=packet).json()
    assert result['imported'] == 1 and not result['errors'], result
    case_url = '/api/cases/' + str(result['items'][0]['case_id'])
    detail = client.get(case_url).json()
    assert detail['form']['airway_disease'] == diseases
    assert detail['form']['laryngeal_stenosis_grade'] == 'II'
    assert detail['form']['tracheal_stenosis_grade'] == 'gt50'
    assert detail['severity']['summary']['pathology'] == 'severe'
