"""Only synthetic rows; verify durable pending lists and atomic registration."""
import copy
import pytest

DAY = '2031-04-01'
OTHER = '2031-04-02'


def row(name='合成待登记甲', selected=False, **extra):
    return dict(name=name, room='E05', hospital_id=' A-01  8 ', surgery_name='合成手术',
                second_line='合成二线', first_line='', selected=selected) | extra


def get(client, day=DAY):
    response = client.get('/api/schedule/draft', params={'date':day})
    assert response.status_code == 200, response.text
    return response.json()


def put(client, rows, revision=0, day=DAY):
    return client.put('/api/schedule/draft', params={'date':day},json=dict(revision=revision,rows=rows))


def register(client, revision=1, indices=None, day=DAY):
    return client.post('/api/schedule/draft/register', params={'date':day},
                       json=dict(revision=revision,indices=[0] if indices is None else indices))


def test_pending_rows_preserve_raw_content_without_registering(client):
    assert get(client) == dict(date=DAY,revision=0,rows=[])
    response = put(client,[row(),row('合成待补乙', selected=True, notes=['缺少信息'])])
    assert response.status_code == 200
    saved = get(client)
    assert saved['revision'] == 1 and len(saved['rows']) == 2
    assert saved['rows'][0]['hospital_id'] == ' A-01  8 '
    assert not saved['rows'][0]['selected'] and saved['rows'][1]['selected']
    assert client.get('/api/schedule',params={'date':DAY}).json() == []
    exported=client.post('/api/portal/export',params={'date':DAY})
    assert exported.status_code==400 and '没有已登记病例' in exported.json()['detail']


def test_dates_and_empty_lists_are_independent(client):
    assert put(client,[row()]).status_code == 200
    assert put(client,[row('合成另一日乙')],day=OTHER).status_code == 200
    assert put(client,[],revision=1).status_code == 200
    assert get(client)['rows'] == []
    assert get(client,OTHER)['rows'][0]['name'] == '合成另一日乙'


def test_stale_save_and_duplicate_initialization_never_overwrite(client):
    assert put(client,[row()]).status_code == 200
    assert put(client,[]).status_code == 409
    assert put(client,[row('合成新版本')],revision=1).status_code == 200
    assert put(client,[],revision=1).status_code == 409
    assert get(client)['rows'][0]['name'] == '合成新版本'


def test_register_one_removes_only_successful_row_atomically(client):
    rows=[row(selected=True),row('合成未选乙'),row('合成失败丙',selected=True)]
    rows[2]['second_line']=''
    assert put(client,rows).status_code == 200
    result=register(client,indices=[0,2])
    assert result.status_code == 201, result.text
    result=result.json()
    assert result['created']==1 and result['errors'][0]['row']==2
    pending=get(client)
    assert pending['revision']==2
    assert [r['name'] for r in pending['rows']]==['合成未选乙','合成失败丙']
    assert not pending['rows'][0]['selected'] and pending['rows'][1]['selected']
    assert pending['rows'][0]['hospital_id']==' A-01  8 '
    assert result['draft']==dict(revision=2,rows=pending['rows'])
    registered=client.get('/api/schedule',params={'date':DAY}).json()
    assert [r['name'] for r in registered]==['合成待登记甲']


def test_stale_registration_cannot_write_cases_or_remove_pending_rows(client):
    assert put(client,[row(selected=True)]).status_code == 200
    assert put(client,[row('合成别处编辑',selected=True)],revision=1).status_code == 200
    assert register(client).status_code == 409
    assert client.get('/api/schedule',params={'date':DAY}).json()==[]
    assert get(client)['rows'][0]['name']=='合成别处编辑'


@pytest.mark.parametrize('indices,status', [([],422),([0],400),([1],400),([0,0],400),([True],422)])
def test_invalid_or_unchecked_selection_never_changes_lists(client,indices,status):
    assert put(client,[row()]).status_code == 200
    before=copy.deepcopy(get(client))
    assert register(client,indices=indices).status_code == status
    assert get(client)==before
    assert client.get('/api/schedule',params={'date':DAY}).json()==[]


def test_registration_failure_rolls_back_cases_and_pending_list(client,monkeypatch):
    from app.api import meta
    original=meta.register_schedule_rows
    assert put(client,[row(selected=True),row('合成留存乙')]).status_code == 200
    before=get(client)
    def fail_after_writes(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('synthetic simulated transaction failure')
    monkeypatch.setattr(meta,'register_schedule_rows',fail_after_writes)
    with pytest.raises(RuntimeError):register(client)
    assert get(client)==before
    assert client.get('/api/schedule',params={'date':DAY}).json()==[]


def test_registering_every_selected_row_retains_an_empty_saved_list(client):
    assert put(client,[row(selected=True)]).status_code == 200
    assert register(client).status_code == 201
    assert get(client)==dict(date=DAY,revision=2,rows=[])
    assert register(client).status_code == 409
    assert len(client.get('/api/schedule',params={'date':DAY}).json())==1


@pytest.mark.parametrize('rows', [[row(selected='true')], [row(hospital_id=None)], [row()]*2001])
def test_invalid_draft_payloads_are_rejected(client,rows):
    assert put(client,rows).status_code == 422
    assert get(client)['revision']==0
