"""Schema addition and old signed handoff compatibility, synthetic data only."""
import pytest
from app.services.form_schema import load_schema, validate, compute_case
from app.services.portal_protocol import check_answers, seal, unseal, PROTOCOL
from tests.test_api import healthy_form

def test_subglottic_option_is_in_airway_disease_group():
    section = next(s for s in load_schema()['sections'] if s['id']=='airway_disease')
    items = section['fields'][0]['items']
    selected = [x for x in items if x['key']=='subglottic_mass']
    assert len(selected)==1 and selected[0]['label']=='声门下肿物'
    assert selected[0]['severity']=='moderate'
    answers = healthy_form(has_airway_disease=True,airway_disease=['subglottic_mass'])
    assert check_answers(answers)==answers and validate(answers)==[]

def test_subglottic_mass_feeds_moderate_pathology_and_suggested_grade():
    out=compute_case(healthy_form(has_airway_disease=True,airway_disease=['subglottic_mass']))
    assert out['errors']==[]
    assert out['severity']==dict(anatomy='none',pathology='moderate',physiology='none')
    assert out['severity_detail']['pathology']==[dict(label='声门下肿物',severity='moderate')]
    assert out['scores']['suggested_grade']['grade']=='2A'

def test_subglottic_mass_does_not_lower_other_severe_findings():
    out=compute_case(healthy_form(has_airway_disease=True,airway_disease=['subglottic_mass','tracheal_stenosis'],tracheal_stenosis_grade='gt50'))
    assert out['severity']['pathology']=='severe'
    assert out['scores']['suggested_grade']['grade']=='3'

def test_deselected_subglottic_mass_does_not_affect_scores():
    baseline=compute_case(healthy_form())
    cleared=compute_case(healthy_form(has_airway_disease=False,airway_disease=['subglottic_mass']))
    assert cleared['severity']==baseline['severity']
    assert cleared['scores']==baseline['scores']

@pytest.mark.parametrize('kind',['assignment','return'])
@pytest.mark.parametrize('version',['9.16-r2','9.16-r3','9.16-r4'])
def test_signed_handoff_accepts_additive_previous_schema(kind,version):
    key='synthetic-compatibility-key-not-production'
    packet=dict(protocol=PROTOCOL,kind=kind,form_version=version,rows=[dict(id='synthetic-one')])
    assert unseal(seal(packet,key),key,kind)==packet

@pytest.mark.parametrize('version',['9.16-r1','9.16-r12',None])
def test_signed_handoff_still_rejects_other_versions(version):
    key='synthetic-compatibility-key-not-production'
    packet=dict(protocol=PROTOCOL,kind='assignment',form_version=version,rows=[dict(id='synthetic-one')])
    with pytest.raises(ValueError,match='表单版本不一致'):
        unseal(seal(packet,key),key,'assignment')

def test_unknown_disease_is_still_rejected():
    with pytest.raises(ValueError,match='字段取值不正确'):
        check_answers({'has_airway_disease':True,'airway_disease':['made_up_disease']})
