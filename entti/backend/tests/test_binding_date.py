from pathlib import Path
import pytest
from sqlalchemy import select
from app.config import settings
from app.models import AuditLog
from app.db import SessionLocal
from tests.test_api import make_case, upload
from tests.test_images import picture

@pytest.fixture(autouse=True)
def upload_space(monkeypatch):
    monkeypatch.setattr(settings, 'upload_min_free_bytes', 0)

@pytest.mark.parametrize('ext,data', [('mp4',b'synthetic-video-one'),('jpg',picture('JPEG'))], ids=['video','image'])
def test_repeat_surgery_delete_only_wrong_media_then_bind_correct_day(client,ext,data):
    old=make_case(client,name='合成同名患者',hospital_id='REPEAT-01',date='2026-10-09')
    new=make_case(client,name='合成同名患者',hospital_id='REPEAT-01',date='2026-11-10')
    def ingest(cid,name,content):
        r=upload(client,name,content);assert r.status_code==201,r.text
        r=client.post('/api/inbox/ingest',json={'rel_path':r.json()['rel_path'],'case_id':cid})
        assert r.status_code==201,r.text
        return r.json()
    keep=ingest(old['id'],'old.png',picture('PNG','green'))
    wrong=ingest(old['id'],'wrong.'+ext,data)
    dup=upload(client,'retry.'+ext,data)
    assert dup.status_code==409 and 'SHA-256' in dup.json()['detail']
    assert dup.headers['x-entti-duplicate-case']==str(old['id'])
    assert dup.headers['x-entti-duplicate-media']==str(wrong['video_id'])
    assert dup.headers['x-entti-duplicate-date']=='2026-10-09'
    r=client.delete('/api/videos/'+str(wrong['video_id']));assert r.status_code==200,r.text
    assert Path(r.json()['moved_to']).read_bytes()==data
    assert not Path(wrong['path']).exists()
    # Adding the second image may renumber the first image's filename.
    assert client.get('/api/videos/'+str(keep['video_id'])+'/file').content==picture('PNG','green')
    assert client.get('/api/cases/'+str(old['id'])).status_code==200
    assert client.get('/api/videos/'+str(wrong['video_id'])+'/file').status_code==404
    rows=client.get('/api/cases',params=dict(q='合成同名患者',date_from='2026-11-10',date_to='2026-11-10')).json()
    assert [c['id'] for c in rows['items']]==[new['id']]
    uploaded=upload(client,'retry.'+ext,data);assert uploaded.status_code==201,uploaded.text
    body=dict(rel_path=uploaded.json()['rel_path'],case_id=new['id'],expected_surgery_date='2026-11-10')
    assert client.post('/api/inbox/preview',json=body).status_code==200
    result=client.post('/api/inbox/ingest',json=body);assert result.status_code==201,result.text
    assert result.json()['final_name'].startswith('20261110')
    assert Path(result.json()['path']).read_bytes()==data
    with SessionLocal() as s:
        log=s.execute(select(AuditLog).where(AuditLog.action=='video.delete')).scalars().all()
        assert len(log)==1 and log[0].detail['case_id']==old['id']

@pytest.mark.parametrize('endpoint',['preview','ingest'])
def test_wrong_date_is_blocked_before_file_moved(client,endpoint):
    old=make_case(client,date='2026-10-09')
    r=upload(client,'current.jpg',picture('JPEG'));rel=r.json()['rel_path']
    r=client.post('/api/inbox/'+endpoint,json=dict(rel_path=rel,case_id=old['id'],expected_surgery_date='2026-11-10'))
    assert r.status_code==409 and '日期' in r.json()['detail']
    assert (settings.inbox_dir/rel).is_file()
    assert client.get('/api/cases/'+str(old['id'])).json()['image_count']==0

def test_case_date_changed_after_preview_requires_reselection(client):
    c=make_case(client,date='2026-11-10')
    rel=upload(client,'date.jpg',picture('JPEG')).json()['rel_path']
    body=dict(rel_path=rel,case_id=c['id'],expected_surgery_date='2026-11-10')
    assert client.post('/api/inbox/preview',json=body).status_code==200
    from app.models import Case
    import datetime as dt
    with SessionLocal() as s:
        s.get(Case,c['id']).surgery_date=dt.date(2026,10,9);s.commit()
    assert client.post('/api/inbox/ingest',json=body).status_code==409
    assert (settings.inbox_dir/rel).is_file()

def test_single_media_delete_failure_restores_file_and_record(client,monkeypatch):
    c=make_case(client)
    data=picture('JPEG');rel=upload(client,'restore.jpg',data).json()['rel_path']
    archived=client.post('/api/inbox/ingest',json=dict(rel_path=rel,case_id=c['id'])).json()
    from app.api import videos
    def fail(*args,**kwargs):raise RuntimeError('synthetic audit failure')
    monkeypatch.setattr(videos,'audit',fail)
    r=client.delete('/api/videos/'+str(archived['video_id']))
    assert r.status_code==500
    assert Path(archived['path']).read_bytes()==data
    assert client.get('/api/cases/'+str(c['id'])).json()['image_count']==1
    assert not list((settings.data_dir/'trash').iterdir())
