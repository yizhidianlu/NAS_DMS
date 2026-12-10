"""Synthetic cases exercise denominators, date boundaries and dashboard drilldowns."""
import datetime as dt
import pytest
from app.api.dashboard import build_dashboard
from app.db import session_scope
from app.models import Case, Schedule, ScheduleDraft, Video
from tests.test_api import healthy_form

D = dt.date(2026, 10, 19)

def case(s, idx, day=D, **kw):
    c = Case(subject_code=f'STAT-{idx}', name=f'合成统计{idx}', name_pinyin=f'hechengtongji{idx}',
             surgery_date=day, hospital_id=f'SYN-{idx}', form_json={}, **kw)
    s.add(c); s.flush()
    return c

def media(s, c, idx, ext='mp4', when=D, size=100, duration=60):
    s.add(Video(case_id=c.id, file_path=f'/synthetic/{idx}.{ext}', final_name=f'{idx}.{ext}',
        original_name=f'{idx}.{ext}', sha256=f'{idx:064x}', size=size, duration=duration,
        ingested_at=dt.datetime.combine(when, dt.time(12))))

def read(start=D, end=D, today=D):
    with session_scope() as s:
        return build_dashboard(s,start,end,today)

def bins(data, key):
    return {r['key']:r['count'] for r in data['distributions'][key]}

def test_empty_defaults_and_zero_denominators(client):
    r = client.get('/api/stats/dashboard'); assert r.status_code == 200
    d = r.json()
    assert d['scope']['days'] == 30 and len(d['trend']['rows']) == 30
    for key in ['completion_pct','difficult_pct','single_attempt_pct','change_pct']:
        assert d['totals'][key] is None
    assert d['totals']['cases'] == 0 and not d['doctors']
    assert all(r['cases']==r['complete']==r['registered']==0 for r in d['trend']['rows'])
    assert d['storage']['total'] > 0

@pytest.mark.parametrize('start,end,status', [
    ('2026-10-20','2026-10-19',400),('2024-01-01','2024-12-31',200),
    ('2024-01-01','2025-01-01',400),('bad','2026-10-19',422),
    ('0001-01-01','0001-01-01',400),('1899-12-31','1900-01-01',400),
    ('9999-12-31','9999-12-31',400),('2026-10-19','2026-10-19',200),
])
def test_date_guards(client,start,end,status):
    assert client.get('/api/stats/dashboard',params=dict(date_from=start,date_to=end)).status_code == status

def test_date_to_minimum_does_not_underflow(client):
    assert client.get('/api/stats/dashboard',params={'date_to':'0001-01-01'}).status_code==400

def test_completeness_future_and_images_are_not_video(client):
    with session_scope() as s:
        a=case(s,1); a.form_json=healthy_form(); media(s,a,1)
        b=case(s,2); b.hospital_id=None; media(s,b,2,ext='PNG')
        c=case(s,3,day=D+dt.timedelta(days=1))
        # Multiple registration rows linked to one case must not inflate case metrics.
        for i, day, cid in [(1,D,a.id),(2,D,a.id),(3,D,None),(4,c.surgery_date,None)]:
            s.add(Schedule(date=day,name=f'合成登记{i}',case_id=cid))
    d=read(end=D+dt.timedelta(days=1)); t=d['totals']
    assert (t['cases'],t['due_cases'],t['future_cases'])==(3,2,1)
    assert (t['complete'],t['completion_pct'],t['incomplete'])==(1,50,1)
    assert (t['registered'],t['unbuilt'],t['future_unbuilt'])==(4,1,1)
    assert (t['missing_video'],t['missing_id'],t['form_empty'])==(1,1,1)
    assert (d['media']['videos'],d['media']['images'])==(1,1)
    assert d['media']['duration_seconds']==60

def test_previous_period_exact_boundaries(client):
    with session_scope() as s:
        for i,offset in enumerate([-5,-4,-3,-2,-1,0,1]):case(s,i,day=D+dt.timedelta(days=offset))
    d=read(start=D-dt.timedelta(days=1))
    assert d['totals']['cases']==2 and d['totals']['previous_cases']==2
    assert d['totals']['delta_cases']==0 and d['totals']['change_pct']==0
    assert d['scope']['previous_from']=='2026-10-16'
    assert d['scope']['previous_to']=='2026-10-17'

def test_unknowns_and_known_denominators(client):
    with session_scope() as s:
        for i,(age,sex,grade,tool,attempt) in enumerate([
            (0,'male',1,'ue_vl',1),(18,'female',2,'flexible',2),
            (40,'male',3,'ue_vl',1),(65,'female',None,None,None),
            (66,None,None,None,None),('bad','other',None,None,None),
            (True,None,None,None,None),(121,None,None,None,None),
        ]):
            c=case(s,i,subjective_grade=grade,tool=tool,attempts=attempt)
            c.form_json={'age':age,'sex':sex}
    d=read()
    assert bins(d,'ages')=={'<18':1,'18–39':1,'40–65':2,'>65':1,'':3}
    assert bins(d,'sex')=={'male':2,'female':2,'':4}
    assert bins(d,'grades')=={'1':1,'2':1,'3':1,'':5}
    assert d['totals']['grade_known']==3 and d['totals']['difficult_pct']==66.7
    assert d['totals']['attempts_known']==3 and d['totals']['single_attempt_pct']==66.7
    assert sum(r['count'] for r in d['distributions']['tools'])==8

def test_doctor_role_dedup_and_exact_drilldown(client):
    with session_scope() as s:
        a=case(s,1,second_line='合成甲',first_line='合成甲',room='E01');a.form_json=healthy_form();media(s,a,1)
        case(s,2,second_line='合成乙',first_line='合成甲',room='E02')
        case(s,3,day=D+dt.timedelta(days=1),second_line='合成乙')
        case(s,4)
    d=read(end=D+dt.timedelta(days=1)); docs={r['name']:r for r in d['doctors']}
    assert docs['合成甲']==dict(name='合成甲',total=2,second=1,first=2,due=2,complete=1,completion_pct=50.0)
    assert docs['合成乙']['total']==2 and docs['合成乙']['due']==1
    assert d['doctor_unknown']==1
    base={'date_from':D.isoformat(),'date_to':D.isoformat()}
    for field,name,expected in [('second_line','合成甲',1),('first_line','合成甲',2),('anesthesiologist','合成甲',2),('room','E02',1)]:
        r=client.get('/api/cases',params={**base,field:name});assert r.status_code==200
        assert r.json()['total']==expected

def test_pending_pool_blank_rows_and_updates(client):
    with session_scope() as s:
        s.add(ScheduleDraft(date=D,rows=[{'name':'合成甲'},{'name':'合成乙','selected':True},{'name':'合成丙','registered':True},{'name':'  '},{}]))
        s.add(ScheduleDraft(date=D-dt.timedelta(days=1),rows=[{'name':'不在范围'}]))
    d=read()
    assert d['totals']['pending']==2 and d['totals']['pending_updates']==1
    assert d['pending_days']==[{'date':D.isoformat(),'pending':2,'updates':1}]

def test_media_cohort_differs_from_ingestion_growth(client):
    with session_scope() as s:
        a=case(s,1);media(s,a,1,when=D-dt.timedelta(days=10),size=1000,duration=None)
        b=case(s,2,day=D-dt.timedelta(days=100));media(s,b,2,when=D,size=2000)
        media(s,b,3,ext='JPG',when=D,size=300)
        media(s,b,4,when=D+dt.timedelta(days=1),size=9999)
    d=read()
    assert d['media']['videos']==1 and d['media']['video_bytes']==1000
    assert d['media']['duration_known']==0 and d['media']['duration_seconds']==0
    assert (d['media']['added_videos'],d['media']['added_images'],d['media']['added_bytes'])==(1,1,2300)
    row=d['trend']['rows'][0];assert row['video_bytes']==2000 and row['image_bytes']==300

def test_weekly_target_partial_weeks_and_current_week(client):
    with session_scope() as s:
        case(s,1,day=dt.date(2026,10,5),tool='ue_vl')
        case(s,2,day=dt.date(2026,10,11),tool='ue_vl')
        case(s,3,day=dt.date(2026,10,12),tool='flexible')
    d=read(start=dt.date(2026,10,1),end=dt.date(2026,10,25))
    rows=d['weekly']['rows']
    assert [r['full_week'] for r in rows]==[False,True,True,False]
    assert rows[1]['counts']['ue_vl']==2 and rows[2]['counts']['flexible']==1
    assert rows[0]['start']=='2026-10-01' and rows[-1]['end']=='2026-10-25'

def test_long_range_weekly_conserves_counts_and_empty_days(client):
    start=D-dt.timedelta(days=89)
    with session_scope() as s:
        for i in range(90):case(s,i,day=start+dt.timedelta(days=i),tool='ue_vl')
    d=read(start=start)
    assert d['trend']['unit']=='week'
    assert sum(r['cases'] for r in d['trend']['rows'])==90
    assert sum(r['counts'].get('ue_vl',0) for r in d['weekly']['rows'])==90
    assert d['trend']['rows'][0]['date']==start.isoformat() and d['trend']['rows'][-1]['end']==D.isoformat()

def test_missing_field_counts_match_missing_api(client):
    with session_scope() as s:
        a=case(s,1);a.form_json={'age':40}
        case(s,2)
    d=read()
    r=client.get('/api/missing',params={'date_from':D.isoformat(),'date_to':D.isoformat()}).json()
    assert d['totals']['form_missing']==2 and d['totals']['form_empty']==1
    assert d['missing_fields'] and all(x['count']==1 for x in d['missing_fields'])
    assert d['totals']['missing_video']==r['counts']['no_video']
    assert 'qc_flags' not in str(d) and 'video_quality' not in str(d)
