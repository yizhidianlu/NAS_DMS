"""Synthetic registrations only: remove and return must commit atomically."""
import copy
from pathlib import Path
import pytest

DAY = '2031-06-01'
OTHER = '2031-06-02'


def row(**changes):
    return dict(date=DAY, room='E05', name='合成退回甲', hospital_id=' A-01  8 ',
                surgery_name='合成手术', second_line='合成二线', first_line='合成一线') | changes


def register(client, **changes):
    values = row(**changes)
    response = client.post('/api/schedule', json=[values])
    assert response.status_code == 201
    records = client.get('/api/schedule', params={'date':values['date']}).json()
    return next(r for r in records if r['hospital_id'] == values['hospital_id'])


def draft(client, day=DAY):
    return client.get('/api/schedule/draft', params={'date':day}).json()


def save(client, rows, day=DAY):
    response = client.put('/api/schedule/draft', params={'date':day},
                          json=dict(revision=draft(client,day)['revision'], rows=rows))
    assert response.status_code == 200
    return draft(client,day)


def pending(**changes):
    values = row(**changes); values.pop('date')
    return dict(values, selected=False, registered=False, notes=[], prefill=values.get('prefill', {}))


def test_remove_returns_full_registration_unchecked_and_can_register_again(client):
    registered = register(client)
    response = client.delete('/api/schedule/%s' % registered['id'])
    assert response.status_code == 200 and response.json()['returned_to_pool'] == 1
    assert client.get('/api/schedule', params={'date':DAY}).json() == []
    saved = draft(client)
    assert saved['rows'] == [pending()]
    assert saved['revision'] == 1
    assert client.delete('/api/schedule/%s' % registered['id']).status_code == 404
    assert draft(client) == saved
    saved['rows'][0]['selected'] = True
    saved = save(client, saved['rows'])
    result = client.post('/api/schedule/draft/register', params={'date':DAY},
                         json=dict(revision=saved['revision'], indices=[0]))
    assert result.status_code == 201 and result.json()['created'] == 1
    assert draft(client)['rows'] == []
    assert len(client.get('/api/schedule',params={'date':DAY}).json()) == 1


def test_return_preserves_other_rows_and_advances_revision_to_block_stale_writes(client):
    registered = register(client)
    saved = save(client,[pending(name='合成未选乙',hospital_id='B',surgery_name='待登记修改'),
                         dict(pending(name='合成已选丙',hospital_id='C'),selected=True)])
    assert client.delete('/api/schedule/%s' % registered['id']).status_code == 200
    after = draft(client)
    assert after['revision'] == saved['revision'] + 1
    assert after['rows'][:2] == saved['rows']
    assert after['rows'][2] == pending()
    assert client.put('/api/schedule/draft',params={'date':DAY},json=dict(revision=saved['revision'],rows=[])).status_code == 409
    assert client.post('/api/schedule/draft/register',params={'date':DAY},json=dict(revision=saved['revision'],indices=[1])).status_code == 409
    assert draft(client) == after


def test_existing_pending_update_is_preserved_without_duplicate_and_deselected(client):
    registered = register(client)
    changed = dict(pending(surgery_name='合成待更新手术',hospital_id=''),selected=True,registered=True,notes=['保留说明'])
    save(client,[changed])
    assert client.delete('/api/schedule/%s' % registered['id']).status_code == 200
    assert draft(client)['rows'] == [dict(changed,hospital_id=' A-01  8 ',selected=False,registered=False)]


def test_return_does_not_merge_different_raw_identifiers_or_touch_other_dates(client):
    registered = register(client)
    different = pending(hospital_id='A-01 8')
    save(client,[different])
    other = save(client,[pending(name='合成次日乙')],day=OTHER)
    assert client.delete('/api/schedule/%s' % registered['id']).status_code == 200
    assert draft(client)['rows'] == [different,pending()]
    assert draft(client,OTHER) == other


def test_empty_placeholder_is_replaced_by_returned_registration(client):
    registered = register(client)
    save(client,[dict(name='',selected=False)])
    assert client.delete('/api/schedule/%s' % registered['id']).status_code == 200
    assert draft(client)['rows'] == [pending()]


def test_full_pool_blocks_removal_and_rolls_back_revision(client):
    registered = register(client)
    before = save(client,[pending(name='合成保留%d'%i,hospital_id='B%d'%i) for i in range(2000)])
    response = client.delete('/api/schedule/%s' % registered['id'])
    assert response.status_code == 409
    assert draft(client) == before
    assert len(client.get('/api/schedule',params={'date':DAY}).json()) == 1


def test_return_failure_does_not_remove_registration_or_modify_pool(client,monkeypatch):
    from app.services import schedule_pool
    registered = register(client)
    before = save(client,[pending(name='合成保留乙',hospital_id='B')])
    original = schedule_pool.return_to_pool
    def fail_after_write(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('synthetic return failure')
    monkeypatch.setattr(schedule_pool,'return_to_pool',fail_after_write)
    with pytest.raises(RuntimeError,match='synthetic return failure'):
        client.delete('/api/schedule/%s' % registered['id'])
    assert draft(client) == before
    assert len(client.get('/api/schedule',params={'date':DAY}).json()) == 1


def linked_case(client, **changes):
    registered = register(client,**changes)
    values = row(**changes)
    response = client.post('/api/cases', json=dict(name=values['name'],hospital_id=values['hospital_id'],
        surgery_date=DAY,schedule_id=registered['id']))
    assert response.status_code == 201, response.text
    return registered, response.json()


def test_case_deletion_returns_linked_registration_with_case_id_backfill(client):
    registered, case = linked_case(client,hospital_id=None)
    from app.db import SessionLocal
    from app.models import Case
    with SessionLocal() as session:
        stored=session.get(Case,case['id']);stored.hospital_id=' B-02  9 ';session.commit()
    response=client.delete('/api/cases/%s'%case['id'])
    assert response.status_code==200 and response.json()['returned_to_pool']==1
    assert client.get('/api/cases/%s'%case['id']).status_code==404
    assert client.get('/api/schedule',params={'date':DAY}).json()==[]
    assert draft(client)['rows']==[pending(hospital_id=' B-02  9 ')]


def test_case_without_registration_does_not_invent_pool_rows(client):
    response=client.post('/api/cases',json=dict(name='合成独立病例',hospital_id='C',surgery_date=DAY))
    assert response.status_code==201
    result=client.delete('/api/cases/%s'%response.json()['id'])
    assert result.status_code==200 and result.json()['returned_to_pool']==0
    assert draft(client)['rows']==[]


def test_case_return_failure_restores_moved_media_and_database(client,make_video,monkeypatch):
    from app.config import settings
    from app.services import schedule_pool
    registered, case=linked_case(client)
    response=client.post('/api/inbox/ingest',json=dict(rel_path=make_video('synthetic-return.mp4'),case_id=case['id']))
    assert response.status_code in (200,201),response.text
    files={p:p.read_bytes() for p in settings.videos_dir.rglob('*.mp4')}
    assert files
    before=copy.deepcopy(draft(client))
    original=schedule_pool.return_to_pool
    def fail_after_write(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('synthetic case return failure')
    monkeypatch.setattr(schedule_pool,'return_to_pool',fail_after_write)
    with pytest.raises(RuntimeError,match='synthetic case return failure'):
        client.delete('/api/cases/%s'%case['id'])
    assert client.get('/api/cases/%s'%case['id']).status_code==200
    assert len(client.get('/api/schedule',params={'date':DAY}).json())==1
    assert draft(client)==before
    assert all(p.exists() and p.read_bytes()==content for p,content in files.items())

def test_return_restores_same_room_source_order_even_when_returned_in_reverse(client):
    items=[dict(pending(name='合成序'+str(i),hospital_id=str(i)),selected=True) for i in range(4)]
    d=save(client,items)
    r=client.post('/api/schedule/draft/register',params={'date':DAY},json={'revision':d['revision'],'indices':[0,2]})
    assert r.status_code==201
    records=client.get('/api/schedule',params={'date':DAY}).json()
    for item in reversed(records):
        assert client.delete('/api/schedule/'+str(item['id'])).status_code==200
    result=draft(client)['rows']
    assert [r['hospital_id'] for r in result]==['0','1','2','3']
    assert not result[0]['selected'] and not result[2]['selected']


def test_legacy_return_uses_natural_room_order(client):
    record=register(client,room='E2')
    save(client,[pending(room='Y10',hospital_id='Y'),pending(room='E10',hospital_id='X'),pending(room='E1',hospital_id='Z')])
    assert client.delete('/api/schedule/'+str(record['id'])).status_code==200
    assert [r['room'] for r in draft(client)['rows']]==['E1','E02','E10','Y10']

def test_startup_reorders_legacy_pool_and_invalidates_old_revision(client):
    d=save(client,[pending(room='Y10',hospital_id='Y'),pending(room='E01',hospital_id='E')])
    from app.db import init_db
    init_db()
    result=draft(client)
    assert [r['room'] for r in result['rows']]==['E01','Y10']
    assert result['revision']==d['revision']+1
    init_db()
    assert draft(client)==result
