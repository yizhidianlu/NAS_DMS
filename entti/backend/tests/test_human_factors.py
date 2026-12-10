"""Coverage for the standalone 人为因素 section, search, scoring neutrality, and portal handoff."""

from pathlib import Path

import pytest

from app.services.form_schema import compute_case, load_schema, validate
from app.services.portal_protocol import check_answers, pack_transfer
from tests.test_api import healthy_form, make_case
from tests.test_automatic_handoff import assignment, keyless_portal
from tests.test_portal import exported, save

OPTIONS = ['muscle_relaxant_abort', 'stylet_shape_abort']


def test_human_factors_section_placement_and_labels():
    schema = load_schema()
    assert schema['version'] == '9.16-r11'
    assert '9.16-r10' in schema['compatible_versions']

    ids = [section['id'] for section in schema['sections']]
    process_idx = ids.index('process')
    assert ids[process_idx + 1] == 'human_factors'
    assert ids[process_idx + 2] == 'post_objective'
    assert ids[process_idx + 3] == 'post_subjective'

    by_id = {section['id']: section for section in schema['sections']}
    section = by_id['human_factors']
    assert section['title'] == '十六、人为因素'
    assert by_id['post_objective']['title'] == '十七、插管后评价 · 客观（IDS）'
    assert by_id['post_subjective']['title'] == '十八、插管后评价 · 主观分级'

    field = section['fields'][0]
    assert field['key'] == 'human_factors'
    assert field['type'] == 'checkbox_multi'
    assert not field.get('required')
    assert not field.get('default')
    assert field['options'] == [
        {'value': 'muscle_relaxant_abort', 'label': '肌松效果不满意中止插管'},
        {'value': 'stylet_shape_abort', 'label': '管芯形状不满意中止插管'},
    ]


@pytest.mark.parametrize('picked', [[], ['muscle_relaxant_abort'], ['stylet_shape_abort'], OPTIONS])
def test_human_factors_valid_and_does_not_affect_scores(picked):
    baseline = compute_case(healthy_form())
    answers = healthy_form(human_factors=picked)
    assert check_answers(answers) == answers
    assert validate(answers) == []
    result = compute_case(answers)
    assert result['errors'] == []
    assert result['severity'] == baseline['severity']
    assert result['scores'] == baseline['scores']


@pytest.mark.parametrize('bad', [
    ['unknown_factor'],
    ['muscle_relaxant_abort', 'muscle_relaxant_abort'],
    'muscle_relaxant_abort',
])
def test_human_factors_rejects_invalid_or_duplicate_values(bad):
    answers = healthy_form(human_factors=bad)
    assert any(err['field'] == 'human_factors' for err in validate(answers))
    with pytest.raises(ValueError):
        check_answers(answers)


def test_save_reload_clear_and_advanced_search(client):
    first = make_case(client, '合成甲', 'HF001')
    second = make_case(client, '合成乙', 'HF002')
    third = make_case(client, '合成丙', 'HF003')

    assert client.put(f'/api/cases/{first["id"]}', json=healthy_form(
        name='合成甲', name_pinyin=first['name_pinyin'], hospital_id='HF001',
        human_factors=['muscle_relaxant_abort'],
    )).status_code == 200
    assert client.put(f'/api/cases/{second["id"]}', json=healthy_form(
        name='合成乙', name_pinyin=second['name_pinyin'], hospital_id='HF002',
        human_factors=OPTIONS,
    )).status_code == 200
    assert client.put(f'/api/cases/{third["id"]}', json=healthy_form(
        name='合成丙', name_pinyin=third['name_pinyin'], hospital_id='HF003',
    )).status_code == 200

    assert client.get(f'/api/cases/{second["id"]}').json()['form']['human_factors'] == OPTIONS

    catalog = client.get('/api/cases/search-fields').json()['sections']
    assert len(catalog) == 18
    hf_section = next(sec for sec in catalog if sec['id'] == 'human_factors')
    assert hf_section['fields'][0]['key'] == 'human_factors'
    assert [o['value'] for o in hf_section['fields'][0]['options']] == OPTIONS

    def search(*filters):
        res = client.post('/api/cases/search', json={'filters': list(filters)})
        assert res.status_code == 200, res.text
        return {item['id'] for item in res.json()['items']}

    assert search({'field': 'human_factors', 'op': 'any', 'value': ['muscle_relaxant_abort']}) == {
        first['id'], second['id'],
    }
    assert search({'field': 'human_factors', 'op': 'all', 'value': OPTIONS}) == {second['id']}
    assert search({'field': 'human_factors', 'op': 'present'}) == {first['id'], second['id']}
    assert search({'field': 'human_factors', 'op': 'missing'}) == {third['id']}

    assert client.put(f'/api/cases/{first["id"]}', json=healthy_form(
        name='合成甲', name_pinyin=first['name_pinyin'], hospital_id='HF001',
        human_factors=[],
    )).status_code == 200
    assert search({'field': 'human_factors', 'op': 'present'}) == {second['id']}


@pytest.mark.parametrize('assignment_version', ['9.16-r2', '9.16-r10'])
def test_portal_handoff_roundtrip_with_human_factors(client, keyless_portal, assignment_version):
    rows, assignment_packet = assignment(client, keyless_portal)
    assignment_packet['payload']['form_version'] = assignment_version
    response = keyless_portal.post('/portal-api/import', json=pack_transfer(assignment_packet['payload']))
    assert response.status_code == 200, response.text

    answers = healthy_form(**rows[0]['answers'])
    answers.update(human_factors=OPTIONS)
    saved = save(keyless_portal, rows[0], **answers)
    packet = exported(keyless_portal, saved)
    assert packet['payload']['form_version'] == '9.16-r11'
    assert packet['payload']['rows'][0]['answers']['human_factors'] == OPTIONS

    result = client.post('/api/portal/import', json=packet).json()
    assert result['imported'] == 1 and not result['errors'], result

    detail = client.get('/api/cases/' + str(result['items'][0]['case_id'])).json()
    assert detail['form']['human_factors'] == OPTIONS
    assert detail['scores'] == saved['computed']['scores']
    assert client.post('/api/portal/import', json=packet).json()['duplicates'] == 1


def test_portal_frontend_groups_include_every_schema_section():
    portal_vue = Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'portal' / 'Portal.vue'
    source = portal_vue.read_text(encoding='utf-8')
    for section in load_schema()['sections']:
        assert f"'{section['id']}'" in source, f"Portal.vue missing section {section['id']}"
