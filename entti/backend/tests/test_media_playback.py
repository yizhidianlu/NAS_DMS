import io, os
from pathlib import Path
import pytest
from PIL import Image
from app.config import settings
from app.db import SessionLocal
from app.models import Video
from tests.test_api import make_case, upload
from tests.test_images import picture

@pytest.fixture(autouse=True)
def upload_space(monkeypatch):
    monkeypatch.setattr(settings,'upload_min_free_bytes',0)

def archive(client,c,name,data):
    r=upload(client,name,data);assert r.status_code==201,r.text
    r=client.post('/api/inbox/ingest',json=dict(rel_path=r.json()['rel_path'],case_id=c['id']))
    assert r.status_code==201,r.text
    return r.json()

def entry(client,c):
    saved=client.get('/api/cases/'+str(c['id'])).json()
    return (saved['videos']+saved['images'])[0]

def test_two_patients_52_and_95_seconds_use_their_own_bytes(client,make_video):
    for i,seconds in enumerate([52,95]):
        c=make_case(client,name='合成播放'+str(i),hospital_id='PLAY-'+str(i))
        rel=make_video('clip'+str(i)+'.mp4',seconds=seconds,size='160x120',rate=2)
        data=(settings.inbox_dir/rel).read_bytes()
        r=client.post('/api/inbox/ingest',json=dict(rel_path=rel,case_id=c['id']));assert r.status_code==201,r.text
        item=entry(client,c)
        assert abs(item['duration']-seconds)<1
        url=item['media_url'];assert 'case_id='+str(c['id']) in url and item['sha256'] in url
        assert client.get(url).content==data
        verify=client.post(url.replace('/file?','/verify?')).json()
        assert verify['matches'] and abs(verify['actual_duration']-seconds)<1
        part=client.get(url,headers={'Range':'bytes=0-127'})
        assert part.status_code==206 and part.content==data[:128]
        assert 'no-store' in part.headers['cache-control']

@pytest.mark.parametrize('kind',['file','thumbnail'])
def test_deleted_id_reuse_never_serves_new_patient_at_old_url(client,kind):
    a=make_case(client,name='合成甲',hospital_id='A');b=make_case(client,name='合成乙',hospital_id='B')
    first=archive(client,a,'a.jpg',picture('JPEG','red'));old=entry(client,a)
    oldurl=old['media_url'] if kind=='file' else old['thumbnail_url']
    assert client.get(oldurl).status_code==200
    assert client.delete('/api/videos/'+str(first['video_id'])).status_code==200
    second=archive(client,b,'b.jpg',picture('JPEG','blue'))
    assert second['video_id']==first['video_id'] # SQLite reuses the highest deleted integer id.
    stale=client.get(oldurl)
    assert stale.status_code==410 and 'no-store' in stale.headers['cache-control']
    new=entry(client,b);newurl=new['media_url'] if kind=='file' else new['thumbnail_url']
    assert newurl!=oldurl and client.get(newurl).status_code==200

def test_same_filename_replaced_has_new_content_url(client):
    c=make_case(client);a=archive(client,c,'a.jpg',picture('JPEG','red'));old=entry(client,c)
    client.delete('/api/videos/'+str(a['video_id']))
    b=archive(client,c,'b.jpg',picture('JPEG','blue'));new=entry(client,c)
    assert a['path']==b['path'] and old['media_url']!=new['media_url']
    assert client.get(old['media_url']).status_code==410
    assert client.get(new['media_url']).content==picture('JPEG','blue')

@pytest.mark.parametrize('kind',['file','thumbnail'])
def test_external_file_change_stops_playback_and_verify_reports_mismatch(client,kind):
    c=make_case(client);r=archive(client,c,'a.bmp',picture('BMP','red'));e=entry(client,c)
    url=e['media_url'] if kind=='file' else e['thumbnail_url']
    assert client.get(url).status_code==200 # Warm integrity cache.
    p=Path(r['path']);original=p.stat();p.write_bytes(picture('BMP','blue'))
    os.utime(p,ns=(original.st_atime_ns,original.st_mtime_ns)) # Same size/mtime, changed ctime.
    assert client.get(url).status_code==409
    report=client.post(e['media_url'].replace('/file?','/verify?')).json()
    assert not report['matches'] and report['actual_sha256']!=report['recorded_sha256']
    assert p.exists()

def test_legacy_poster_is_regenerated_from_current_original(client):
    c=make_case(client);r=archive(client,c,'blue.jpg',picture('JPEG','blue'))
    with SessionLocal() as s:
        v=s.get(Video,r['video_id']);Path(v.thumbnail_path).unlink()
        wrong=settings.thumbs_dir/'legacy-poster.jpg';wrong.write_bytes(picture('JPEG','red'))
        v.thumbnail_path=str(wrong);s.commit()
    e=entry(client,c);resp=client.get(e['thumbnail_url']);assert resp.status_code==200
    with Image.open(io.BytesIO(resp.content)) as im:
        red,green,blue=im.getpixel((10,10));assert blue>200 and red<10

def test_nginx_redirect_resolves_checked_file_and_encoded_path(client):
    c=make_case(client);r=archive(client,c,'x.jpg',picture('JPEG'));e=entry(client,c)
    resp=client.get(e['media_url'],headers={'X-ENTTI-Accel':'1'})
    assert resp.status_code==200 and resp.content==b''
    assert resp.headers['x-accel-redirect'].startswith('/_entti_media/')
    assert 'no-store' in resp.headers['cache-control']
    assert client.get(e['media_url'].replace('case_id='+str(c['id']),'case_id=9999'),headers={'X-ENTTI-Accel':'1'}).status_code==410
