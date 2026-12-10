"""病例：创建、填表、检索、审核。"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from ..config import settings
from ..db import get_session, next_subject_code
from ..deps import audit, get_operator
from ..models import STATUS_DRAFT, Case, Schedule, Video, join_anes, split_anes
from ..services import case_search, completeness, form_schema, naming
from ..services.tools import case_tools, selected_tools
from ..services import ingest as ingest_svc

router = APIRouter()


# --- 序列化 -----------------------------------------------------------------

def _media_url(v: Video) -> Optional[str]:
    """Resolve current DB identity before nginx sends bytes; never cache by filename."""
    return "/api/videos/%s/file?case_id=%s&sha256=%s" % (v.id, v.case_id, v.sha256)


def _video_dict(v: Video) -> Dict[str, Any]:
    return {
        "media_url": _media_url(v),
        "media_type": "image" if v.is_image else "video",
        "thumbnail_url": ("/api/videos/%s/thumbnail?case_id=%s&sha256=%s" % (v.id, v.case_id, v.sha256)
                          if v.thumbnail_path else None),
        "id": v.id, "seq": v.seq, "final_name": v.final_name,
        "original_name": v.original_name, "size": v.size, "sha256": v.sha256,
        "duration": v.duration, "width": v.width, "height": v.height,
        "fps": v.fps, "codec": v.codec, "qc_flags": (v.qc_flags or []) if v.is_image else [],
        "playable": v.playable, "qc_ok": v.qc_ok,
        "has_thumbnail": bool(v.thumbnail_path),
        "ingested_by": v.ingested_by,
        "ingested_at": v.ingested_at.isoformat(timespec="seconds") if v.ingested_at else None,
    }


def _brief(c: Case) -> Dict[str, Any]:
    issues = completeness.case_issues(c)
    return {
        "id": c.id, "subject_code": c.subject_code, "name": c.name,
        "name_pinyin": c.name_pinyin, "hospital_id": c.hospital_id,
        "surgery_date": c.surgery_date.isoformat(),
        "surgery_name": c.surgery_name, "room": c.room,
        "second_line": c.second_line, "first_line": c.first_line,
        "anesthesiologist": c.anesthesiologist, "tool": c.tool, "tools": case_tools(c),
        "attempts": c.attempts, "subjective_grade": c.subjective_grade,
        "suggested_grade": c.suggested_grade, "ids_score": c.ids_score,
        "special_notes": c.special_notes or [],
        "issues": issues, "complete": not issues,
        "video_count": sum(1 for v in c.videos if not v.is_image),
        "image_count": sum(1 for v in c.videos if v.is_image),
        "video_issues": 0,
        "updated_at": c.updated_at.isoformat(timespec="seconds") if c.updated_at else None,
    }


def _full(c: Case) -> Dict[str, Any]:
    d = _brief(c)
    d.update({
        "form_version": c.form_version,
        "form": c.form_json or {},
        "scores": c.scores_json or {},
        "severity": c.severity_json or {},
        "pinyin_locked": c.pinyin_locked,
        "created_by": c.created_by, "updated_by": c.updated_by,
        "videos": [_video_dict(v) for v in c.videos if not v.is_image],
        "images": [_video_dict(v) for v in c.videos if v.is_image],
    })
    return d


# --- 创建 -------------------------------------------------------------------

class CaseIn(BaseModel):
    name: str
    hospital_id: Optional[str] = None       # 日间病人建档时可以还没有，入库视频前必须补上
    surgery_date: dt.date
    name_pinyin: Optional[str] = None
    surgery_name: Optional[str] = None
    surgery_abbr: Optional[str] = None
    room: Optional[str] = None
    second_line: Optional[str] = None       # 二线
    first_line: Optional[str] = None        # 一线
    anesthesiologist: Optional[str] = None  # 旧版「主麻」，只为兼容
    schedule_id: Optional[int] = None

    @field_validator("hospital_id", mode="before")
    @classmethod
    def _clean_hid(cls, v: Any) -> Optional[str]:
        return naming.clean_hospital_id(v)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_case(body: CaseIn, request: Request,
                session: Session = Depends(get_session),
                operator: str = Depends(get_operator)) -> Dict[str, Any]:
    pinyin = (body.name_pinyin or "").strip()
    if not pinyin:
        try:
            pinyin = naming.to_pinyin(body.name)
        except naming.NamingError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    second, first = body.second_line, body.first_line
    if not (second or first) and body.anesthesiologist:
        second, first = split_anes(body.anesthesiologist)
    case = Case(
        subject_code=next_subject_code(session, body.surgery_date),
        name=body.name, name_pinyin=pinyin, hospital_id=body.hospital_id,
        surgery_date=body.surgery_date, surgery_name=body.surgery_name,
        surgery_abbr=body.surgery_abbr, room=body.room,
        second_line=second, first_line=first,
        anesthesiologist=join_anes(second, first),
        status=STATUS_DRAFT, created_by=operator, updated_by=operator,
        form_json={}, scores_json={}, severity_json={}, special_notes=[],
    )
    session.add(case)
    session.flush()

    if body.schedule_id:
        sch = session.get(Schedule, body.schedule_id)
        if sch is not None:
            sch.case_id = case.id
            from ..services.preop_basics import seed_case
            seed_case(case, sch.prefill)

    audit(session, request, operator, "case.create", "case", case.id,
          {"subject_code": case.subject_code, "hospital_id": case.hospital_id})
    session.commit()
    session.refresh(case)
    return _full(case)


# --- 检索 -------------------------------------------------------------------

class SearchParams(BaseModel):
    q: Optional[str] = Field(default=None, description="姓名/拼音/住院号/术式/诊断全文检索")
    tool: Optional[str] = None
    anesthesiologist: Optional[str] = None
    second_line: Optional[str] = None
    first_line: Optional[str] = None
    room: Optional[str] = None
    subjective_grade: Optional[int] = None
    date_from: Optional[dt.date] = None
    date_to: Optional[dt.date] = None
    has_video: Optional[bool] = None
    qc_issues: Optional[bool] = None  # Retained for old callers.
    page: int = Field(default=1, ge=1)
    size: int = Field(default=30, ge=1, le=200)
    sort_by: Literal["surgery_date", "attempts", "ids_score"] = "surgery_date"
    sort_dir: Literal["asc", "desc"] = "desc"


def _search_cases(params: SearchParams, session: Session, filters=()) -> Dict[str, Any]:
    stmt = select(Case)
    term = (params.q or "").strip()
    if term:
        columns = (Case.name, Case.name_pinyin, Case.hospital_id, Case.surgery_name,
                   Case.subject_code, func.json_extract(Case.form_json, "$.diagnosis"))
        hits = [col.contains(term, autoescape=True) for col in columns]
        if term.isalnum():
            hits.append(Case.id.in_(text("SELECT rowid FROM cases_fts WHERE cases_fts MATCH :m")
                                    .bindparams(m='"' + term + '"*')))
        stmt = stmt.where(or_(*hits))
    if params.tool:
        stmt = stmt.where(case_search.has_tool(params.tool))
    if params.second_line:
        stmt = stmt.where(Case.second_line == params.second_line)
    if params.first_line:
        stmt = stmt.where(Case.first_line == params.first_line)
    if params.anesthesiologist:        # 二线或一线是这个人都算
        stmt = stmt.where(or_(Case.second_line == params.anesthesiologist,
                              Case.first_line == params.anesthesiologist,
                              Case.anesthesiologist == params.anesthesiologist))
    if params.room:
        stmt = stmt.where(Case.room == params.room)
    if params.subjective_grade is not None:
        stmt = stmt.where(Case.subjective_grade == params.subjective_grade)
    if params.date_from:
        stmt = stmt.where(Case.surgery_date >= params.date_from)
    if params.date_to:
        stmt = stmt.where(Case.surgery_date <= params.date_to)
    if params.has_video is not None:
        sub = select(Video.case_id).where(Video.case_id == Case.id, ~Video.is_image)
        stmt = stmt.where(sub.exists() if params.has_video else ~sub.exists())
    if filters:
        try:
            stmt = stmt.where(*case_search.conditions(filters))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    total = session.execute(
        select(func.count()).select_from(stmt.subquery())).scalar_one()
    sort_column = getattr(Case, params.sort_by)
    order = sort_column.asc() if params.sort_dir == "asc" else sort_column.desc()
    rows = session.execute(
        stmt.options(selectinload(Case.videos)).order_by(order.nulls_last(), Case.id.desc())
            .offset((params.page - 1) * params.size).limit(params.size)).scalars().all()
    return {"total": total, "page": params.page, "size": params.size,
            "items": [_brief(c) for c in rows]}


@router.get("")
def search_cases(params: Annotated[SearchParams, Query()],
                 session: Session = Depends(get_session)) -> Dict[str, Any]:
    return _search_cases(params, session)


@router.get("/search-fields")
def search_fields() -> Dict[str, Any]:
    return case_search.catalog()


@router.post("/search")
def search_form(body: case_search.SearchBody, params: Annotated[SearchParams, Query()],
                session: Session = Depends(get_session)) -> Dict[str, Any]:
    return _search_cases(params, session, body.filters)


@router.get("/{case_id}")
def get_case(case_id: int, session: Session = Depends(get_session)) -> Dict[str, Any]:
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "病例不存在")
    return _full(case)


# --- 保存表单 ---------------------------------------------------------------

@router.put("/{case_id}")
def save_case(case_id: int, request: Request,
              answers: Dict[str, Any] = Body(...),
              session: Session = Depends(get_session),
              operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """保存表单。后端重算全部评分并以后端结果为准——前端的即时分数只作显示。

    校验不通过不拒绝保存（允许存草稿），但错误会原样返回，且状态留在待完成。
    """
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "病例不存在")
    result = form_schema.compute_case(answers)

    # 姓名、拼音、住院号：归档后锁定，防止文件名与库内记录对不上
    new_name = (answers.get("name") or "").strip()
    new_pinyin = (answers.get("name_pinyin") or "").strip()
    new_hid = naming.clean_hospital_id(answers.get("hospital_id"))
    if case.pinyin_locked:
        # A case form opened before registration correction must not restore old
        # identity fields or move the surgery date without renaming its archive.
        if ((new_name and new_name != case.name) or
            (answers.get("surgery_date") and str(answers["surgery_date"])[:10] != case.surgery_date.isoformat())):
            raise HTTPException(409, "病例身份资料已变化或需要纠正，请到「术前登记 → 编辑」修改；旧表单请刷新后再保存")
        if new_pinyin and new_pinyin != case.name_pinyin:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "该病例已有视频归档，姓名拼音已锁定为 %s。"
                "请到「术前登记 → 编辑」更改，保存后归档文件同步改名。" % case.name_pinyin)
        if new_hid and new_hid != case.hospital_id:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "该病例已有视频归档，住院号已锁定为 %s。"
                "请到「术前登记 → 编辑」更改，保存后归档文件同步改名。" % case.hospital_id)
    else:
        if new_name:
            case.name = new_name
        if new_pinyin:
            case.name_pinyin = new_pinyin
        if new_hid:         # 日间病人建档时没有住院号，多半就是在这里补上的
            case.hospital_id = new_hid

    if answers.get("surgery_date"):
        try:
            case.surgery_date = dt.date.fromisoformat(str(answers["surgery_date"])[:10])
        except ValueError:
            pass

    scores = result["scores"]
    case.form_json = answers
    case.form_version = result["form_version"]
    case.scores_json = scores
    case.severity_json = {"summary": result["severity"],
                          "detail": result["severity_detail"]}
    case.surgery_abbr = answers.get("surgery_abbr") or case.surgery_abbr
    # 手术间、手术名称、二线、一线不在表单里，由术前登记维护（改登记会同步到病例）。
    # 这里不再从表单答案回写，免得一个开着很久的病例页保存时把登记页刚改的值盖回去
    if 'tool' in answers:
        # Legacy column is a compatibility/index hint; full selection lives in form_json.
        choices = selected_tools(answers['tool'])
        case.tool = choices[0] if choices else None
    case.attempts = answers.get("attempts") if answers.get("attempts") is not None else case.attempts
    case.subjective_grade = answers.get("subjective_grade") or case.subjective_grade
    case.ids_score = (scores.get("ids") or {}).get("score")
    case.suggested_grade = (scores.get("suggested_grade") or {}).get("grade")
    case.special_notes = answers.get("special_notes") or []
    case.updated_by = operator

    audit(session, request, operator, "case.save", "case", case.id,
          {"errors": len(result["errors"])})
    session.commit()
    session.refresh(case)
    out = _full(case)
    out["errors"] = result["errors"]
    return out


# --- 删除 -------------------------------------------------------------------

@router.delete("/{case_id}")
def delete_case(case_id: int, request: Request,
                session: Session = Depends(get_session),
                operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """删除病例（测试数据、登记错人）。

    按科室要求（2026-09-28）不设管理口令；兜底靠三条：前端二次确认、
    视频移入回收目录不真删、审计日志记下操作人和 IP。另有每日快照。

    关联的术前登记退回原日期待登记池；已有媒体移入 data/trash，不真删。
    """
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "病例不存在")
    trash = settings.data_dir / "trash"
    stamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    moved: List[tuple] = []
    try:
        for v in case.videos:
            src = Path(v.file_path)
            if src.is_file():
                trash.mkdir(parents=True, exist_ok=True)
                dst = trash / ("%s__%s" % (stamp, src.name))
                ingest_svc.move_file(src, dst, sha256=v.sha256)
                moved.append((dst, src))
    except OSError as exc:
        for dst, src in reversed(moved):          # 已挪走的放回原处，病例保持完整
            try:
                ingest_svc.move_file(dst, src)
            except OSError:
                pass
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "视频移入回收目录失败，病例未删除：%s" % ingest_svc.os_reason(exc))

    try:
        from ..services.schedule_pool import return_to_pool
        rows = session.execute(select(Schedule).where(Schedule.case_id == case.id)).scalars().all()
        returned = return_to_pool(session, rows, operator, case=case)
        audit(session, request, operator, "case.delete", "case", case.id,
              {"subject_code": case.subject_code, "name": case.name,
               "hospital_id": case.hospital_id, "status": case.status,
               "schedule_rows": [r.id for r in rows], "returned_to_pool": returned,
               "videos_moved_to": [str(d) for d, _ in moved]})
        for r in rows:
            session.delete(r)
        session.flush()     # 登记行引用病例，且两者之间没有 ORM 关系，必须先落库再删病例
        session.delete(case)
        session.commit()
    except Exception:
        session.rollback()
        # A failed pool/DB write must not leave an undeleted case without its files.
        for dst, src in reversed(moved):
            try:
                ingest_svc.move_file(dst, src)
            except OSError:
                pass
        raise
    return {"ok": True, "videos_moved": len(moved), "schedule_rows": len(rows),
            "returned_to_pool": returned}
