"""Retired video quality rules must not surface even for legacy records."""
import pytest
from tests.test_api import make_case

@pytest.mark.parametrize('meta,suffix,playable',[
 ({'available':True,'codec':'h264','width':640,'height':480,'fps':25,'duration':1},'.mp4',True),
 ({'available':True,'codec':'hevc','width':3840,'height':2160,'fps':60,'duration':1},'.MOV',False),
 ({'available':False,'error':'missing probe'},'.mp4',False),
 ({'available':True},'.avi',False),
])
def test_no_video_compliance_rules(client,meta,suffix,playable):
 from app.services.media import inspect_media
 assert inspect_media(meta,suffix)==([],playable)


def legacy(client):
 from app.db import session_scope
 from app.models import Video
 c=make_case(client)
 flags=[{'code':'fps','message':'legacy fps issue'},{'code':'not_playable','message':'legacy preview issue'}]
 with session_scope() as s:
  v=Video(case_id=c['id'],file_path='/synthetic-only/legacy.mov',final_name='legacy.mov',original_name='legacy.mov',size=123,sha256='a'*64,playable=False,qc_flags=flags)
  s.add(v);s.flush();vid=v.id
 return c,vid


def test_legacy_marks_never_appear_in_responses_or_filter_cases(client):
 c,vid=legacy(client)
 detail=client.get('/api/cases/'+str(c['id'])).json()
 assert detail['videos'][0]['qc_flags']==[] and detail['video_issues']==0
 assert detail['videos'][0]['playable'] is False
 assert client.get('/api/cases',params={'qc_issues':'true'}).json()['total']==1
 assert client.get('/api/stats/overview').json()['video_qc_issues']==0
 q=client.get('/api/stats/video-quality').json()
 assert q['enabled'] is False and q['compliant_pct'] is None and q['issues']=={}
 assert client.get('/api/stats/weekly-report').json()['video_issues']==[]


def test_upgrade_removes_old_video_marks_without_changing_media_or_images(client):
 c,vid=legacy(client)
 from app.db import init_db,session_scope
 from app.models import Video
 with session_scope() as s:
  im=Video(case_id=c['id'],file_path='/synthetic-only/image.png',final_name='image.png',original_name='image.png',sha256='b'*64,qc_flags=[{'code':'image_invalid','message':'test'}])
  s.add(im);s.flush();iid=im.id
 init_db();init_db()
 with session_scope() as s:
  v=s.get(Video,vid)
  assert v.qc_flags==[] and v.sha256=='a'*64 and v.file_path=='/synthetic-only/legacy.mov'
  assert v.playable is False and s.get(Video,iid).qc_flags[0]['code']=='image_invalid'
