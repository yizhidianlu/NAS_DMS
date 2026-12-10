"""统计面板。

面板要回答的问题来自《喉镜临床数据采集标准流程》：
每周各工具是否收够 10 例、困难气道累计多少、男女比与年龄是否达标、
还有多少待处理。
"""

from __future__ import annotations

import datetime as dt
import shutil
from collections import Counter
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..config import settings
from ..db import get_session
from ..models import Case, Dictionary, Schedule, Video
from ..services import completeness

from ..services.tools import case_tools

router = APIRouter()

WEEKLY_TARGET = 10          # 采集流程：每种工具每周不少于 10 例


def _week_start(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def _tool_labels(session: Session) -> Dict[str, str]:
    rows = session.execute(
        select(Dictionary.key, Dictionary.value)
        .where(Dictionary.type == "tool")).all()
    return {k: v for k, v in rows}


@router.get("/overview")
def overview(session: Session = Depends(get_session)) -> Dict[str, Any]:
    today = dt.date.today()
    wk = _week_start(today)
    month_start = today.replace(day=1)

    def count(*where) -> int:
        return session.execute(
            select(func.count()).select_from(Case).where(*where)).scalar_one()

    total = session.execute(select(func.count()).select_from(Case)).scalar_one()
    videos = session.execute(select(func.count()).select_from(Video).where(~Video.is_image)).scalar_one()
    images = session.execute(select(func.count()).select_from(Video).where(Video.is_image)).scalar_one()
    size = session.execute(select(func.coalesce(func.sum(Video.size), 0)).where(~Video.is_image)).scalar_one()
    image_size = session.execute(select(func.coalesce(func.sum(Video.size), 0)).where(Video.is_image)).scalar_one()

    no_video = session.execute(
        select(func.count()).select_from(Case)
        .where(~select(Video.case_id).where(Video.case_id == Case.id, ~Video.is_image).exists())
    ).scalar_one()

    du = shutil.disk_usage(str(settings.videos_dir))

    # 缺项漏项：只看手术日期在今天及以前的，口径与「缺项漏项」页一致
    past = session.execute(select(Case).options(selectinload(Case.videos))
                           .where(Case.surgery_date <= today)).scalars().all()
    incomplete = sum(1 for c in past if completeness.case_issues(c))
    unbuilt = session.execute(
        select(func.count()).select_from(Schedule)
        .where(Schedule.case_id.is_(None), Schedule.date <= today)).scalar_one()

    return {
        "as_of": today.isoformat(),
        "cases_total": total,
        "cases_this_week": count(Case.surgery_date >= wk),
        "cases_this_month": count(Case.surgery_date >= month_start),
        "videos_total": videos,
        "images_total": images,
        "images_bytes": int(image_size),
        "videos_bytes": int(size),
        "cases_incomplete": incomplete,
        "cases_complete": len(past) - incomplete,
        "schedule_unbuilt": unbuilt,
        "missing_video": no_video,
        "video_qc_issues": 0,
        "storage": {"total": du.total, "used": du.used, "free": du.free},
    }


@router.get("/weekly-tools")
def weekly_tools(weeks: int = Query(default=8, ge=1, le=52),
                 session: Session = Depends(get_session)) -> Dict[str, Any]:
    """每周各工具例数，带 ≥10 例达标线。不达标的周在界面上标红。"""
    labels = _tool_labels(session)
    start = _week_start(dt.date.today()) - dt.timedelta(weeks=weeks - 1)

    rows = session.execute(
        select(Case).where(Case.surgery_date >= start)).scalars().all()

    buckets: Dict[str, Counter] = {}
    for case in rows:
        buckets.setdefault(_week_start(case.surgery_date).isoformat(), Counter()).update(case_tools(case))

    week_keys = [(start + dt.timedelta(weeks=i)).isoformat() for i in range(weeks)]
    tools = sorted(set(labels) | {t for c in rows for t in case_tools(c)})

    series = []
    for t in tools:
        counts = [buckets.get(w, Counter()).get(t, 0) for w in week_keys]
        series.append({"tool": t, "label": labels.get(t, t), "counts": counts,
                       "below_target": [c < WEEKLY_TARGET for c in counts]})
    return {"weeks": week_keys, "target": WEEKLY_TARGET, "series": series}


@router.get("/distribution")
def distribution(session: Session = Depends(get_session)) -> Dict[str, Any]:
    """样本均衡性与分级分布。年龄性别从表单 JSON 里取。"""
    rows = session.execute(
        select(Case.form_json, Case.subjective_grade, Case.suggested_grade,
               Case.special_notes)).all()

    sex = Counter()
    age_bins = Counter()
    in_range = 0
    subj = Counter()
    cross = Counter()
    notes = Counter()

    for form, sg, sug, sn in rows:
        form = form or {}
        s = form.get("sex")
        if s:
            sex[s] += 1
        age = form.get("age")
        try:
            age = int(age)
        except (TypeError, ValueError):
            age = None
        if age is not None:
            age_bins["%d-%d" % (age // 10 * 10, age // 10 * 10 + 9)] += 1
            if 18 <= age <= 65:
                in_range += 1
        if sg:
            subj[str(sg)] += 1
        if sg and sug:
            cross["%s|%s" % (sug, sg)] += 1
        for n in (sn or []):
            notes[n] += 1

    total = len(rows)
    return {
        "total": total,
        "sex": {"male": sex.get("male", 0), "female": sex.get("female", 0),
                "ratio": (round(sex.get("male", 0) / sex["female"], 2)
                          if sex.get("female") else None)},
        "age_bins": dict(sorted(age_bins.items())),
        "age_18_65": {"count": in_range,
                      "pct": round(in_range * 100.0 / total, 1) if total else None},
        "subjective_grade": dict(subj),
        "suggested_vs_actual": dict(cross),
        "special_notes": dict(notes.most_common()),
    }


@router.get("/video-quality")
def video_quality(session: Session = Depends(get_session)) -> Dict[str, Any]:
    # Compatibility endpoint for old clients: QC is disabled, never a 100% claim.
    rows = session.execute(select(Video.playable).where(~Video.is_image)).scalars().all()
    return {"enabled": False, "total": len(rows), "compliant": None,
            "compliant_pct": None, "not_playable": sum(not p for p in rows), "issues": {}}


@router.get("/weekly-report")
def weekly_report(week_of: Optional[dt.date] = None,
                  session: Session = Depends(get_session)) -> Dict[str, Any]:
    """周回顾会用的一页汇总。"""
    wk = _week_start(week_of or dt.date.today())
    end = wk + dt.timedelta(days=6)
    labels = _tool_labels(session)

    cases = session.execute(
        select(Case).where(Case.surgery_date >= wk,
                           Case.surgery_date <= end)).scalars().all()

    by_tool = Counter(t for c in cases for t in case_tools(c))
    shortfall = [{"tool": t, "label": labels.get(t, t),
                  "count": by_tool.get(t, 0),
                  "short_by": WEEKLY_TARGET - by_tool.get(t, 0)}
                 for t in sorted(labels)
                 if by_tool.get(t, 0) < WEEKLY_TARGET]

    no_video = [c for c in cases if not any(not v.is_image for v in c.videos)]

    return {
        "week_start": wk.isoformat(), "week_end": end.isoformat(),
        "target_per_tool": WEEKLY_TARGET,
        "cases": len(cases),
        "videos": sum(1 for c in cases for v in c.videos if not v.is_image),
        "images": sum(1 for c in cases for v in c.videos if v.is_image),
        "by_tool": {t: by_tool.get(t, 0) for t in sorted(labels)},
        "below_target": shortfall,
        "difficult_airway": sum(1 for c in cases if (c.subjective_grade or 0) >= 2),
        "awake_intubation": sum(1 for c in cases
                                if "awake_intubation" in (c.special_notes or [])),
        "missing_video": [{"id": c.id, "name": c.name,
                           "hospital_id": c.hospital_id} for c in no_video],
        "video_issues": [],
    }
