"""Manual registration corrections: all identities and media are synthetic."""
import datetime as dt
import hashlib
from pathlib import Path

import pytest
from sqlalchemy import select
from app.config import settings
from app.db import SessionLocal
from app.models import Case, Video, AuditLog
from app.services import naming
from tests.test_api import _built, _sch, TODAY, healthy_form


def media(case, ext='mp4', index=0):
    with SessionLocal() as db:
        c=db.get(Case,case['id'])
        folder=settings.videos_dir / f'{c.surgery_date.year:04d}' / f'{c.surgery_date.month:02d}'
        if ext=='png': folder /= 'images'
        folder.mkdir(parents=True,exist_ok=True)
        name=naming.build_filename(c.surgery_date,c.name_pinyin,c.hospital_id,ext,seq=index or None)
        path=folder/name
        content=f'synthetic-{case["id"]}-{ext}-{index}'.encode()
        path.write_bytes(content)
        v=Video(case_id=c.id,seq=index or None,file_path=str(path),final_name=name,
                original_name='synthetic.'+ext,sha256=hashlib.sha256(content).hexdigest(),size=len(content))
        db.add(v);c.pinyin_locked=True;db.commit()
        return path,content


def current(client,c): return client.get(f'/api/cases/{c["id"]}').json()


def test_manual_raw_identifier_keeps_media_form_and_handoff(client):
    row,c=_built(client)
    # Existing clinical answers survive an identity correction.
    assert client.put(f'/api/cases/{c["id"]}',json=healthy_form(age=43)).status_code==200
    video,video_bytes=media(c)
    image,image_bytes=media(c,'png')
    hid=' 00Ab-123  x '
    response=client.put(f'/api/schedule/{row["id"]}',json=_sch(hospital_id=hid))
    assert response.status_code==200,response.text
    assert response.json()['media_renamed']==2
    saved=current(client,c)
    assert saved['hospital_id']==saved['form']['hospital_id']==hid
    assert saved['form']['age']==43 and saved['id']==c['id']
    assert not video.exists() and not image.exists()
    for entry,content in [(saved['videos'][0],video_bytes),(saved['images'][0],image_bytes)]:
        assert '__id-' in entry['final_name']
        assert naming.parse_filename(entry['final_name'])['hospital_id']==hid
        assert client.get(f'/api/videos/{entry["id"]}/file').content==content
    handoff=client.post('/api/portal/export',params={'date':TODAY}).json()['payload']['rows'][0]
    assert handoff['info']['hospital_id']==handoff['answers']['hospital_id']==hid
    with SessionLocal() as db:
        log=db.scalars(select(AuditLog).where(AuditLog.action=='schedule.update')).one()
        assert len(log.detail['media_renamed'])==2


def test_name_date_move_and_thumbnail_stays_accessible(client):
    row,c=_built(client); old,data=media(c)
    day='2032-02-03'
    response=client.put(f'/api/schedule/{row["id"]}',json=_sch(date=day,name='李四',hospital_id='0099'))
    assert response.status_code==200,response.text
    saved=current(client,c); entry=saved['videos'][0]
    assert saved['name']=='李四' and saved['name_pinyin']=='lisi'
    assert saved['form']['surgery_date']==day and saved['form']['name']=='李四'
    assert entry['media_url'].startswith(f'/api/videos/{entry["id"]}/file?')
    assert client.get(entry['media_url']).content == data
    assert not old.exists() and client.get(f'/api/videos/{entry["id"]}/file').content==data
    assert not client.get('/api/schedule',params={'date':TODAY}).json()


def test_same_patient_group_resequence(client):
    row,a=_built(client)
    assert client.post('/api/schedule',json=[_sch(room='E04',hospital_id='999')]).status_code==201
    other=next(r for r in client.get('/api/schedule',params={'date':TODAY}).json() if r['room']=='E04')
    b=client.post('/api/cases',json=dict(name=other['name'],hospital_id=other['hospital_id'],
        surgery_date=TODAY,room='E04',schedule_id=other['id'])).json()
    pa,ba=media(a);pb,bb=media(b)
    response=client.put(f'/api/schedule/{other["id"]}',json=_sch(room='E04'))
    assert response.status_code==200,response.text
    aa=current(client,a)['videos'][0];ab=current(client,b)['videos'][0]
    assert aa['seq']==1 and ab['seq']==2
    assert client.get(f'/api/videos/{aa["id"]}/file').content==ba
    assert client.get(f'/api/videos/{ab["id"]}/file').content==bb
    # Moving it out again also restores the old group's single-file name.
    response=client.put(f'/api/schedule/{other["id"]}',json=_sch(room='E04',hospital_id='999'))
    assert response.status_code==200,response.text
    assert current(client,a)['videos'][0]['seq'] is None
    assert current(client,b)['videos'][0]['seq'] is None
    assert client.get(f'/api/videos/{aa["id"]}/file').content==ba
    assert client.get(f'/api/videos/{ab["id"]}/file').content==bb


def test_collision_preserves_everything(client):
    row,c=_built(client);old,data=media(c)
    dest=old.with_name(naming.build_filename(TODAY,c['name_pinyin'],'999','mp4'))
    dest.write_bytes(b'other file')
    response=client.put(f'/api/schedule/{row["id"]}',json=_sch(hospital_id='999'))
    assert response.status_code==409,response.text
    assert old.read_bytes()==data and dest.read_bytes()==b'other file'
    assert current(client,c)['hospital_id']=='123456'


@pytest.mark.parametrize('failure',['move','commit','audit'])
def test_failure_rolls_back_media_and_metadata(client,monkeypatch,failure):
    row,c=_built(client);a,ba=media(c);b,bb=media(c,'png')
    import app.services.identity_edit as edit
    if failure=='move':
        original=edit._move;calls=0
        def fail(src,dst):
            nonlocal calls
            calls+=1
            if calls==4: raise PermissionError('synthetic failure')
            return original(src,dst)
        monkeypatch.setattr(edit,'_move',fail)
    elif failure=='commit':
        from sqlalchemy.orm import Session
        def fail(*args,**kwargs): raise RuntimeError('synthetic commit failure')
        monkeypatch.setattr(Session,'commit',fail)
    else:
        import app.api.meta as api
        def fail(*args,**kwargs): raise RuntimeError('synthetic audit failure')
        monkeypatch.setattr(api,'audit',fail)
    try: response=client.put(f'/api/schedule/{row["id"]}',json=_sch(hospital_id='999'))
    except RuntimeError:
        assert failure in ('commit','audit')
    else: assert response.status_code==409,response.text
    assert a.read_bytes()==ba and b.read_bytes()==bb
    assert current(client,c)['hospital_id']=='123456'


def test_missing_source_fails_without_clearing_identity(client):
    row,c=_built(client);path,_=media(c);path.unlink()
    response=client.put(f'/api/schedule/{row["id"]}',json=_sch(hospital_id='999'))
    assert response.status_code==409 and '缺失' in response.json()['detail']
    assert current(client,c)['hospital_id']=='123456'


def test_empty_hid_allowed_before_media_only(client):
    row,c=_built(client)
    response=client.put(f'/api/schedule/{row["id"]}',json=_sch(hospital_id=''))
    assert response.status_code==200 and current(client,c)['hospital_id'] is None
    assert client.put(f'/api/schedule/{row["id"]}',json=_sch()).status_code==200
    path,data=media(c)
    response=client.put(f'/api/schedule/{row["id"]}',json=_sch(hospital_id=''))
    assert response.status_code==400
    assert path.read_bytes()==data and current(client,c)['hospital_id']=='123456'


def test_stale_archived_form_cannot_undo_registration_correction(client):
    row,c=_built(client);media(c)
    day='2032-02-03'
    assert client.put(f'/api/schedule/{row["id"]}',json=_sch(date=day)).status_code==200
    response=client.put(f'/api/cases/{c["id"]}',json=healthy_form())
    assert response.status_code==409
    assert current(client,c)['surgery_date']==day
