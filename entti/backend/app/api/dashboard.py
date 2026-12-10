"""Date-scoped dashboard. Completeness is current state, never a completion event."""
import datetime as dt
import math
import shutil
from collections import Counter, defaultdict

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import get_session
from ..config import settings
from ..models import Case, Schedule, ScheduleDraft, Video, Dictionary
from ..services.completeness import case_issues
from ..services.tools import case_tools

router = APIRouter()
UNKNOWN = '未填写'


def pct(n, total):
    return round(100 * n / total, 1) if total else None


def numeric(value, low, high):
    if isinstance(value, bool) or value in (None, ''):
        return None
    try:
        n = float(value)
        return n if math.isfinite(n) and low <= n <= high else None
    except (ValueError, TypeError):
        return None


def distribution(counter, total, labels=None):
    labels = labels or {}
    return [dict(key=k, label=labels.get(k, k) or UNKNOWN, count=n, pct=pct(n, total))
            for k, n in sorted(counter.items(), key=lambda x: (-x[1], str(x[0])))]


def build_dashboard(session, start, end, today):
    days = (end - start).days + 1
    previous_start, previous_end = start - dt.timedelta(days=days), start - dt.timedelta(days=1)
    cases = session.execute(select(Case).options(selectinload(Case.videos)).where(
        Case.surgery_date.between(start, end))).scalars().all()
    schedules = session.execute(select(Schedule).where(Schedule.date.between(start, end))).scalars().all()
    previous = session.execute(select(Case.id).where(Case.surgery_date.between(previous_start, previous_end))).scalars().all()
    drafts = session.execute(select(ScheduleDraft).where(ScheduleDraft.date.between(start, end))).scalars().all()
    labels = dict(session.execute(select(Dictionary.key, Dictionary.value).where(Dictionary.type == 'tool')).all())
    due = [c for c in cases if c.surgery_date <= today]
    issues = {c.id: case_issues(c) for c in due}
    complete = {cid for cid, errors in issues.items() if not errors}
    counts = Counter(i['code'] for errors in issues.values() for i in errors)
    unbuilt = [s for s in schedules if s.case_id is None and s.date <= today]
    pending = [dict(date=d.date.isoformat(), pending=sum(bool((r.get('name') or '').strip()) and not r.get('registered', False) for r in d.rows),
                    updates=sum(bool((r.get('name') or '').strip()) and bool(r.get('registered')) for r in d.rows)) for d in drafts]
    pending = sorted((d for d in pending if d['pending'] or d['updates']), key=lambda d:d['date'], reverse=True)
    tool = Counter(t for c in cases for t in (case_tools(c) or ['']))
    grade = Counter(str(c.subjective_grade) if c.subjective_grade in (1, 2, 3) else '' for c in cases)
    sex, ages, rooms, doctors = Counter(), Counter(), Counter(), defaultdict(lambda:dict(total=0, second=0, first=0, due=0, complete=0))
    attempts = []
    for c in cases:
        form = c.form_json or {}
        sex[form.get('sex') if form.get('sex') in ('male', 'female') else ''] += 1
        age = numeric(form.get('age'), 0, 120)
        ages['' if age is None else '<18' if age < 18 else '18–39' if age < 40 else '40–65' if age <= 65 else '>65'] += 1
        rooms[c.room or ''] += 1
        for name in {c.second_line, c.first_line} - {None, ''}:
            doctors[name]['total'] += 1
            doctors[name]['second'] += c.second_line == name
            doctors[name]['first'] += c.first_line == name
            doctors[name]['due'] += c.id in issues
            doctors[name]['complete'] += c.id in complete
        n = numeric(c.attempts, 1, 100)
        if n is not None: attempts.append(n)
    n = len(cases)
    videos = [v for c in cases for v in c.videos if not v.is_image]
    images = [v for c in cases for v in c.videos if v.is_image]
    durations = [v.duration for v in videos if v.duration is not None and v.duration >= 0]
    daily = {start + dt.timedelta(days=i):dict(registered=0, cases=0, complete=0, video_bytes=0, image_bytes=0, video_added=0, image_added=0) for i in range(days)}
    for c in cases:
        daily[c.surgery_date]['cases'] += 1
        daily[c.surgery_date]['complete'] += c.id in complete
    for s in schedules: daily[s.date]['registered'] += 1
    # File growth intentionally follows ingestion date across all case cohorts.
    additions = session.execute(select(Video).where(Video.ingested_at >= dt.datetime.combine(start, dt.time()),
        Video.ingested_at < dt.datetime.combine(end + dt.timedelta(days=1), dt.time()))).scalars().all()
    for v in additions:
        d = daily[v.ingested_at.date()]
        prefix = 'image' if v.is_image else 'video'
        d[prefix+'_bytes'] += v.size or 0
        d[prefix+'_added'] += 1
    buckets = {}
    weekly = defaultdict(Counter)
    for day, values in daily.items():
        key = day if days <= 62 else max(start, day - dt.timedelta(days=day.weekday()))
        b = buckets.setdefault(key, dict(date=key.isoformat(), end=day.isoformat(), **{k:0 for k in values}))
        b['end'] = day.isoformat()
        for k, v in values.items(): b[k] += v
    for c in cases:
        weekly[c.surgery_date-dt.timedelta(days=c.surgery_date.weekday())].update(case_tools(c) or [''])
    week_rows = []
    day = start - dt.timedelta(days=start.weekday())
    while day <= end:
        last = day + dt.timedelta(days=6)
        week_rows.append(dict(start=max(day,start).isoformat(), end=min(last,end).isoformat(),
            full_week=day >= start and last <= end and last < today,
            counts=dict(weekly[day])))
        day += dt.timedelta(days=7)
    du = shutil.disk_usage(str(settings.videos_dir))
    fields = Counter(f for errors in issues.values() for i in errors for f in i.get('fields', []))
    return dict(
        scope=dict(date_from=start.isoformat(), date_to=end.isoformat(), today=today.isoformat(), days=days,
                   previous_from=previous_start.isoformat(), previous_to=previous_end.isoformat()),
        totals=dict(registered=len(schedules), cases=n, previous_cases=len(previous), delta_cases=n-len(previous),
                    change_pct=round((n-len(previous))*100/len(previous),1) if previous else None,
                    due_cases=len(due), future_cases=n-len(due), complete=len(complete), completion_pct=pct(len(complete),len(due)),
                    incomplete=len(due)-len(complete), unbuilt=len(unbuilt), future_unbuilt=sum(s.case_id is None and s.date>today for s in schedules),
                    missing_video=counts['no_video'], missing_id=counts['no_hospital_id'], form_missing=counts['form_empty']+counts['form_incomplete'],
                    form_empty=counts['form_empty'], pending=sum(d['pending'] for d in pending), pending_updates=sum(d['updates'] for d in pending),
                    difficult=grade['2']+grade['3'], grade_known=n-grade[''], difficult_pct=pct(grade['2']+grade['3'],n-grade['']),
                    single_attempt=sum(a==1 for a in attempts), attempts_known=len(attempts), single_attempt_pct=pct(sum(a==1 for a in attempts),len(attempts))),
        distributions=dict(tools=distribution(tool,n,labels), grades=distribution(grade,n,{'1':'1级 · 常规','2':'2级 · 高阶','3':'3级 · 清醒'}),
                           sex=distribution(sex,n,{'male':'男','female':'女'}), ages=distribution(ages,n), rooms=distribution(rooms,n)),
        doctors=[dict(name=name, **v, completion_pct=pct(v['complete'],v['due'])) for name,v in sorted(doctors.items(),key=lambda kv:(-kv[1]['total'],kv[0]))],
        doctor_unknown=sum(not c.second_line and not c.first_line for c in cases),
        missing_fields=distribution(fields,len(due))[:10], pending_days=pending,
        trend=dict(unit='day' if days<=62 else 'week', rows=list(buckets.values())),
        weekly=dict(target=10, tools=[dict(key=k,label=labels.get(k,k) or UNKNOWN) for k in sorted(set(labels)|set(tool))], rows=week_rows),
        media=dict(videos=len(videos), images=len(images), video_bytes=sum(v.size or 0 for v in videos), image_bytes=sum(v.size or 0 for v in images),
                   duration_seconds=round(sum(durations),1), duration_known=len(durations),
                   added_videos=sum(not v.is_image for v in additions), added_images=sum(v.is_image for v in additions),
                   added_bytes=sum(v.size or 0 for v in additions)),
        storage=dict(total=du.total,used=du.used,free=du.free,used_pct=pct(du.used,du.total)))


@router.get('/dashboard')
def dashboard(date_from: dt.date | None = None, date_to: dt.date | None = None,
              session: Session = Depends(get_session)):
    today = dt.date.today()
    end = date_to or today
    if end < dt.date(1900,1,1) or end >= dt.date(9999,12,31):
        raise HTTPException(400, '日期必须在1900年至9999年12月30日之间')
    start = date_from or (end - dt.timedelta(days=29))
    if start > end or (end-start).days >= 366 or start < dt.date(1900,1,1) or end >= dt.date(9999,12,31):
        raise HTTPException(400, '请选择开始日不晚于结束日、最多366天的日期范围')
    return build_dashboard(session,start,end,today)
