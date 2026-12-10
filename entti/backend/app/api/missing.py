"""缺项漏项清单：取代原来的审核页。

两类问题一起列：
  · 已登记未建档——这台手术的数据整个没采（最严重，排最前）
  · 病例不齐全——缺住院号、缺视频、表单必填项没填完
只看手术日期在今天及以前的；补齐之后自动从清单里消失，不需要谁去点「通过」。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..db import get_session
from ..models import Case, Schedule
from ..services import completeness

router = APIRouter()

ISSUE_CODES = ("unbuilt", "no_hospital_id", "no_video", "form_empty", "form_incomplete")


@router.get("/missing")
def missing(date_from: Optional[dt.date] = None,
            date_to: Optional[dt.date] = None,
            session: Session = Depends(get_session)) -> Dict[str, Any]:
    today = dt.date.today()
    upper = min(date_to, today) if date_to else today

    sq = select(Schedule).where(Schedule.case_id.is_(None), Schedule.date <= upper)
    cq = (select(Case).options(selectinload(Case.videos))
          .where(Case.surgery_date <= upper))
    if date_from:
        sq = sq.where(Schedule.date >= date_from)
        cq = cq.where(Case.surgery_date >= date_from)

    items: List[Dict[str, Any]] = []
    for r in session.execute(sq).scalars():
        items.append({
            "kind": "schedule", "schedule_id": r.id, "case_id": None,
            "date": r.date.isoformat(), "name": r.name, "hospital_id": r.hospital_id,
            "room": r.room, "second_line": r.second_line, "first_line": r.first_line,
            "anesthesiologist": r.anesthesiologist,
            "surgery_name": r.surgery_name,
            "issues": [{"code": "unbuilt", "label": "已登记未建档"}],
        })

    checked = 0
    for c in session.execute(cq).scalars():
        checked += 1
        issues = completeness.case_issues(c)
        if not issues:
            continue
        items.append({
            "kind": "case", "schedule_id": None, "case_id": c.id,
            "subject_code": c.subject_code,
            "date": c.surgery_date.isoformat(), "name": c.name, "hospital_id": c.hospital_id,
            "room": c.room, "second_line": c.second_line, "first_line": c.first_line,
            "anesthesiologist": c.anesthesiologist,
            "surgery_name": c.surgery_name, "video_count": sum(1 for v in c.videos if not v.is_image),
            "image_count": sum(1 for v in c.videos if v.is_image),
            "issues": issues,
        })

    # 日期新的在前；同一天里「未建档」排在病例前面
    items.sort(key=lambda it: (it["date"], it["kind"] == "schedule", it["name"] or ""),
               reverse=True)

    counts = {code: 0 for code in ISSUE_CODES}
    for it in items:
        for i in it["issues"]:
            counts[i["code"]] += 1
    return {
        "as_of": today.isoformat(),
        "counts": counts,
        "cases_checked": checked,
        "cases_with_issues": sum(1 for it in items if it["kind"] == "case"),
        "items": items,
    }
