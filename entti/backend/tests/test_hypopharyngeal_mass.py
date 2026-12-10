from app.services.form_schema import compute_case, load_schema
from app.services.portal_protocol import check_answers, pack_transfer
from tests.test_api import healthy_form
from tests.test_automatic_handoff import assignment, keyless_portal
from tests.test_portal import exported, save


def test_hypopharyngeal_mass_can_be_recorded_on_its_own():
    section = next(section for section in load_schema()['sections'] if section['id'] == 'airway_disease')
    items = {item['key']: item for item in section['fields'][0]['items']}
    assert items['hypopharyngeal_mass']['label'] == '下咽肿物'
    assert items['supraglottic_mass']['label'] == '喉咽声门上肿物'

    baseline = compute_case(healthy_form())
    answers = healthy_form(has_airway_disease=True, airway_disease=['hypopharyngeal_mass'])
    assert check_answers(answers) == answers
    result = compute_case(answers)
    assert result['errors'] == []
    assert result['severity'] == baseline['severity']
    assert result['scores'] == baseline['scores']


def test_handoff_keeps_hypopharyngeal_mass_and_existing_choice(client, keyless_portal):
    rows, assignment_packet = assignment(client, keyless_portal)
    assignment_packet['payload']['form_version'] = '9.16-r9'
    response = keyless_portal.post('/portal-api/import', json=pack_transfer(assignment_packet['payload']))
    assert response.status_code == 200, response.text

    diseases = ['hypopharyngeal_mass', 'supraglottic_mass']
    answers = healthy_form(**rows[0]['answers'])
    answers.update(has_airway_disease=True, airway_disease=diseases, supraglottic_mass_grade='obstructing')
    saved = save(keyless_portal, rows[0], **answers)
    packet = exported(keyless_portal, saved)
    assert packet['payload']['form_version'] == '9.16-r10'
    result = client.post('/api/portal/import', json=packet).json()
    assert result['imported'] == 1 and not result['errors'], result

    case = client.get('/api/cases/' + str(result['items'][0]['case_id'])).json()
    assert case['form']['airway_disease'] == diseases
    assert case['form']['supraglottic_mass_grade'] == 'obstructing'
    assert case['severity']['summary']['pathology'] == 'severe'
