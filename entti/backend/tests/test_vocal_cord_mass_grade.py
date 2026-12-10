import pytest

from app.services.form_schema import compute_case, load_schema
from app.services.portal_protocol import check_answers, pack_transfer
from tests.test_api import healthy_form
from tests.test_automatic_handoff import assignment, keyless_portal
from tests.test_portal import exported, save


GRADE_KEY = 'vocal_cord_mass_grade'
LABELS = ['无遮挡', '遮挡＜25%', '25～50%', '50～75%', '＞75%']


def test_current_options_are_five_obstruction_bands():
    section = next(section for section in load_schema()['sections'] if section['id'] == 'airway_disease')
    item = next(item for item in section['fields'][0]['items'] if item['key'] == 'vocal_cord_mass')
    new_options = [opt for opt in item['grades']['options'] if not opt.get('legacy')]
    assert [opt['label'] for opt in new_options] == LABELS
    for option in new_options:
        answers = healthy_form(has_airway_disease=True, airway_disease=['vocal_cord_mass'],
                               vocal_cord_mass_grade=option['value'])
        assert check_answers(answers) == answers
        result = compute_case(answers)
        assert result['errors'] == []
        suggestion = result['scores']['suggested_grade']
        assert suggestion['status'] == 'pending' and 'grade' not in suggestion


@pytest.mark.parametrize(('grade', 'severity', 'suggestion'), [
    ('lt50_upper', 'moderate', '2A'), ('lt50_lower', 'severe', '3'),
])
def test_historical_grade_is_kept_and_scored_as_before(grade, severity, suggestion):
    answers = healthy_form(has_airway_disease=True, airway_disease=['vocal_cord_mass'],
                           vocal_cord_mass_grade=grade)
    assert check_answers(answers) == answers
    result = compute_case(answers)
    assert result['errors'] == []
    assert result['severity']['pathology'] == severity
    assert result['scores']['suggested_grade']['grade'] == suggestion


@pytest.mark.parametrize('grade', ['lt50_upper', 'gt75'])
def test_handoff_keeps_original_or_new_grade(client, keyless_portal, grade):
    rows, assignment_packet = assignment(client, keyless_portal)
    assignment_packet['payload']['form_version'] = '9.16-r8'
    response = keyless_portal.post('/portal-api/import', json=pack_transfer(assignment_packet['payload']))
    assert response.status_code == 200, response.text
    answers = healthy_form(**rows[0]['answers'])
    answers.update(has_airway_disease=True, airway_disease=['vocal_cord_mass'], vocal_cord_mass_grade=grade)
    saved = save(keyless_portal, rows[0], **answers)
    packet = exported(keyless_portal, saved)
    assert packet['payload']['form_version'] == '9.16-r10'
    result = client.post('/api/portal/import', json=packet).json()
    assert result['imported'] == 1 and not result['errors'], result
    detail = client.get('/api/cases/' + str(result['items'][0]['case_id'])).json()
    assert detail['form'][GRADE_KEY] == grade
    assert detail['suggested_grade'] == ('2A' if grade == 'lt50_upper' else None)
