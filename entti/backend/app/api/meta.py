"""健康检查、表单定义、实时评分、字典、拼音预览、术前登记。"""

from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .. import __version__
from ..config import settings
from ..db import get_session
from ..deps import audit, get_operator, require_admin_token
from ..models import Case, Dictionary, Schedule, join_anes, split_anes
from ..services import form_schema, media, naming, preop_import, roster
from ..services.identity_edit import correct_archive
from ..services.preop_basics import PreopBasics, basics_dict, seed_case

router = APIRouter()


# --- 健康检查 ---------------------------------------------------------------

@router.get("/health")
def health() -> Dict[str, Any]:
    return {
        "ok": True,
        "version": __version__,
        "form_version": form_schema.load_schema()["version"],
        "media_tools": media.tools_available(),
        "admin_token_set": bool(settings.admin_token),
        "paths": {
            "inbox": str(settings.inbox_dir),
            "videos": str(settings.videos_dir),
            "data": str(settings.data_dir),
            "export": str(settings.export_dir),
        },
    }


# --- 表单定义与实时评分 -----------------------------------------------------

@router.get("/form/schema")
def get_form_schema() -> Dict[str, Any]:
    return form_schema.load_schema()


@router.post("/form/compute")
def compute(answers: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """前端每次改动都可以调，用于即时显示分数。保存时后端会重算并以后端为准。"""
    result = form_schema.compute_case(answers)
    try:
        result["filename_preview"] = naming.build_filename(
            answers.get("surgery_date"), str(answers.get("name_pinyin") or ""),
            answers.get("hospital_id"), "mp4")
        result["filename_preview_error"] = None
    except naming.NamingError as exc:
        result["filename_preview"] = None
        result["filename_preview_error"] = str(exc)
    return result


# --- 拼音预览 ---------------------------------------------------------------

class PinyinIn(BaseModel):
    name: str


@router.post("/pinyin")
def pinyin(body: PinyinIn) -> Dict[str, Any]:
    try:
        return {"name": body.name, "pinyin": naming.to_pinyin(body.name), "ok": True}
    except naming.NamingError as exc:
        return {"name": body.name, "pinyin": "", "ok": False, "message": str(exc)}


# --- 术间与人员名单（来自排班系统的静态快照） ------------------------------

@router.get("/roster")
def get_roster() -> Dict[str, Any]:
    """术前登记的手术间下拉框、二线/一线选择器都用它。"""
    return roster.load()


@router.get("/surgery-names")
def surgery_names(q: str = Query(default="", max_length=100),
                  limit: int = Query(default=50, ge=1, le=200),
                  session: Session = Depends(get_session)) -> Dict[str, Any]:
    """手术名称输入框的检索：排班系统快照 + ENT-TI 自己登记过的名称。"""
    used: Dict[str, int] = {}
    for model in (Schedule, Case):
        # 已建档的病例名称来自登记，别重复计数：病例只补登记里没有的名称
        rows = session.execute(select(model.surgery_name, func.count())
                               .where(model.surgery_name.isnot(None))
                               .group_by(model.surgery_name)).all()
        for name, n in rows:
            if model is Schedule or name not in used:
                used[name] = used.get(name, 0) + n
    return roster.search_surgeries(q, used, limit)


# --- 字典 -------------------------------------------------------------------

@router.get("/dicts")
def list_dicts(type: Optional[str] = None,
               session: Session = Depends(get_session)) -> Dict[str, List[Dict[str, Any]]]:
    q = select(Dictionary).where(Dictionary.active.is_(True))
    if type:
        q = q.where(Dictionary.type == type)
    rows = session.execute(q.order_by(Dictionary.type, Dictionary.sort, Dictionary.id)).scalars()
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r.type, []).append({"key": r.key, "value": r.value, "sort": r.sort})
    return out


class DictIn(BaseModel):
    type: str
    key: str
    value: str
    sort: int = 0


@router.post("/dicts", status_code=status.HTTP_201_CREATED)
def upsert_dict(body: DictIn, request: Request,
                session: Session = Depends(get_session),
                operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """录入时补充术式简写等会走这里——字典是边用边长起来的，不需要管理口令。"""
    row = session.execute(
        select(Dictionary).where(Dictionary.type == body.type,
                                 Dictionary.key == body.key)).scalars().first()
    created = row is None
    if created:
        row = Dictionary(type=body.type, key=body.key, value=body.value, sort=body.sort)
        session.add(row)
    else:
        row.value, row.sort, row.active = body.value, body.sort, True
    audit(session, request, operator,
          "dict.create" if created else "dict.update", "dictionary",
          "%s/%s" % (body.type, body.key), {"value": body.value})
    session.commit()
    return {"type": row.type, "key": row.key, "value": row.value, "created": created}


@router.delete("/dicts/{type}/{key}", dependencies=[Depends(require_admin_token)])
def deactivate_dict(type: str, key: str, request: Request,
                    session: Session = Depends(get_session),
                    operator: str = Depends(get_operator)) -> Dict[str, Any]:
    row = session.execute(
        select(Dictionary).where(Dictionary.type == type,
                                 Dictionary.key == key)).scalars().first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "字典项不存在")
    row.active = False          # 停用而非删除，历史记录里的旧值仍要能翻译
    audit(session, request, operator, "dict.deactivate", "dictionary",
          "%s/%s" % (type, key))
    session.commit()
    return {"ok": True}


# --- 术前登记 ---------------------------------------------------------------

class ScheduleIn(BaseModel):
    prefill: PreopBasics = PreopBasics()
    date: dt.date
    room: Optional[str] = None
    name: Optional[str] = None              # 空白由 _row_problem 逐行报错，不让整批 422
    hospital_id: Optional[str] = None       # 日间病人登记时往往还没有，可空
    surgery_name: Optional[str] = None
    second_line: Optional[str] = None       # 二线
    first_line: Optional[str] = None        # 一线
    anesthesiologist: Optional[str] = None  # 旧版「主麻」，只为兼容还开着旧页面的浏览器

    @field_validator("hospital_id", mode="before")
    @classmethod
    def _clean_hid(cls, v: Any) -> Optional[str]:
        return naming.clean_hospital_id(v)

    @field_validator("room", "name", "surgery_name", "second_line", "first_line",
                     "anesthesiologist", mode="before")
    @classmethod
    def _strip(cls, v: Any) -> Any:
        return (v.strip() or None) if isinstance(v, str) else v

    @field_validator("room", mode="after")
    @classmethod
    def _norm_room(cls, v: Optional[str]) -> Optional[str]:
        return roster.normalize_room(v)

    @model_validator(mode="after")
    def _legacy_anes(self) -> "ScheduleIn":
        if not (self.second_line or self.first_line) and self.anesthesiologist:
            self.second_line, self.first_line = split_anes(self.anesthesiologist)
        return self


def _row_problem(r: ScheduleIn) -> Optional[str]:
    """一行登记能否提交。返回 None 表示可以，否则是给录入员看的原因。"""
    if not r.name:
        return "姓名必填"
    try:
        naming.to_pinyin(r.name)            # 提前暴露无法转拼音的姓名
    except naming.NamingError as exc:
        return str(exc)
    if not (r.second_line or r.first_line):
        return "二线、一线至少填一个"
    return None


def _schedule_dict(r: Schedule, case_hid: Optional[str] = None) -> Dict[str, Any]:
    return {
        "id": r.id, "date": r.date.isoformat(), "room": r.room, "name": r.name,
        # 登记时没有住院号、建档后在病例表单里补上的，这里显示病例上的住院号
        "hospital_id": r.hospital_id or case_hid, "surgery_name": r.surgery_name,
        "second_line": r.second_line, "first_line": r.first_line,
        "anesthesiologist": r.anesthesiologist, "case_id": r.case_id,
        "prefill": r.prefill or {},
    }


def _apply(row: Schedule, r: ScheduleIn) -> None:
    row.prefill = {**(row.prefill or {}), **basics_dict(r.prefill)}
    row.room, row.surgery_name = r.room, r.surgery_name
    row.second_line, row.first_line = r.second_line, r.first_line
    row.anesthesiologist = join_anes(r.second_line, r.first_line)


def _sync_case_details(session: Session, row: Schedule) -> None:
    """已建档的，把手术间、手术名称、二线、一线同步到病例上（这些不进文件名，随时可改）。"""
    case = session.get(Case, row.case_id) if row.case_id else None
    if case is not None:
        seed_case(case, row.prefill)
        case.room, case.surgery_name = row.room, row.surgery_name
        case.second_line, case.first_line = row.second_line, row.first_line
        case.anesthesiologist = row.anesthesiologist


@router.get("/schedule")
def list_schedule(date: Optional[dt.date] = Query(default=None),
                  session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    q = select(Schedule, Case.hospital_id).outerjoin(Case, Case.id == Schedule.case_id)
    if date:
        q = q.where(Schedule.date == date)
    rows = session.execute(q.order_by(Schedule.date.desc(), Schedule.room)).all()
    return [_schedule_dict(r, case_hid) for r, case_hid in rows]


def _match_schedule(session: Session, r: ScheduleIn) -> Optional[Schedule]:
    """找出这一行对应的已有登记：同一天、同一手术间的同一位患者只留一条。

    有住院号按住院号认人；没有住院号（日间病人）按姓名认人。
    带着住院号再粘贴一次时，先找同名、还没有住院号的那条——这样是把住院号
    补上，而不是另起一条重复的。
    """
    same_slot = select(Schedule).where(Schedule.date == r.date, Schedule.room == r.room)
    if (r.hospital_id or "").strip():
        hit = session.execute(
            same_slot.where(Schedule.hospital_id == r.hospital_id)).scalars().first()
        if hit is not None:
            return hit
        candidates = session.execute(same_slot.where(Schedule.name == r.name)).scalars().all()
        return next((row for row in candidates if not (row.hospital_id or "").strip()), None)
    return session.execute(same_slot.where(Schedule.name == r.name)).scalars().first()


@router.post("/schedule", status_code=status.HTTP_201_CREATED)
def create_schedule(rows: List[ScheduleIn], request: Request,
                    session: Session = Depends(get_session),
                    operator: str = Depends(get_operator)) -> Dict[str, Any]:
    result = register_schedule_rows(rows, request, session, operator)
    session.commit()
    return result


def register_schedule_rows(rows: List[ScheduleIn], request: Request,
                           session: Session, operator: str) -> Dict[str, Any]:
    """住院总录入手术清单，支持整表提交（前端可从 Excel 粘贴）。

    重复提交是更新而非新增（认人规则见 _match_schedule），这样重复粘贴一次
    不会把清单搞乱；手术当天带着住院号再粘贴一次，就能把缺的住院号补齐。
    有问题的行（姓名转不了拼音、二线一线都没填）单独报错跳过，不影响其他行。
    """
    created, updated, filled, errors = 0, 0, 0, []
    accepted_rows = []
    for i, r in enumerate(rows):
        problem = _row_problem(r)
        if problem:
            errors.append({"row": i + 1, "name": r.name, "message": problem})
            continue
        existing = _match_schedule(session, r)
        if existing:
            existing.name = r.name
            _apply(existing, r)
            if r.hospital_id is not None and not (existing.hospital_id or "").strip():
                existing.hospital_id = r.hospital_id
                filled += bool(r.hospital_id.strip())
                # 已经建档的，病例上的住院号也一并补上（病例上已有的不动）
                case = session.get(Case, existing.case_id) if existing.case_id else None
                if case is not None and not (case.hospital_id or "").strip():
                    case.hospital_id = r.hospital_id
            _sync_case_details(session, existing)
            updated += 1
        else:
            row = Schedule(created_by=operator, date=r.date, name=r.name,
                           hospital_id=r.hospital_id)
            _apply(row, r)
            session.add(row)
            created += 1
        session.flush()     # 会话关了 autoflush，不刷的话同一批里后面的行查不到前面刚加的
        accepted_rows.append(existing if existing else row)
    from ..services.portal_bridge import queue_rows
    queue_rows(session, accepted_rows)
    audit(session, request, operator, "schedule.import", "schedule", None,
          {"created": created, "updated": updated, "filled": filled, "errors": len(errors)})
    return {"created": created, "updated": updated, "filled": filled, "errors": errors}


IMPORT_MAX_BYTES = 10 * 1024 * 1024


@router.post("/schedule/import")
async def import_schedule(request: Request,
                          date: dt.date = Query(...),
                          filename: str = Query(default="", max_length=255),
                          session: Session = Depends(get_session),
                          operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """加载排班系统导出的「术前录入表」，只生成录入草稿，不写库。

    请求体就是 xlsx 文件本身（同视频直传，不走 multipart），只在内存里解析、不落盘。
    草稿由前端放进录入区，录入员核对后仍走 POST /schedule 提交——逐行校验、
    按人认、补住院号、同步病例这些逻辑全部复用。
    """
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > IMPORT_MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "文件超过 10 MB，不像术前录入表")
    data = await request.body()
    if len(data) > IMPORT_MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "文件超过 10 MB，不像术前录入表")
    try:
        parsed = preop_import.parse_workbook(data, filename)
    except preop_import.PreopImportError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    want = date.isoformat()
    warnings = list(parsed["warnings"])
    in_file = parsed["rows"]
    if not parsed["dates_found"]:
        warnings.append("表里没有手术日期，全部按 %s 处理" % want)
        picked = in_file
    else:
        picked = [r for r in in_file if r["date"] == want]
    out, registered = [], 0
    for r in picked:
        probe = ScheduleIn(date=date, room=r["room"], name=r["name"],
                           hospital_id=r["hospital_id"] or None)
        hit = _match_schedule(session, probe)
        registered += bool(hit)
        out.append({**{k: r[k] for k in ("site", "room", "name", "hospital_id", "surgery_name",
                                         "second_line", "first_line", "notes", "prefill")},
                    "registered": bool(hit)})
    no_staff = sum(1 for x in out if not (x["second_line"] or x["first_line"]))
    stats = {"file_rows": parsed["file_rows"], "imported": len(out), "registered": registered,
             "other_date": len(in_file) - len(picked), "no_staff": no_staff}
    audit(session, request, operator, "schedule.import_file", "schedule", None,
          {"file": filename[:120], "date": want, **stats})
    session.commit()
    return {"rows": out, "stats": stats, "dates_found": parsed["dates_found"], "warnings": warnings}


@router.put("/schedule/{sid}")
def update_schedule(sid: int, r: ScheduleIn, request: Request,
                    session: Session = Depends(get_session),
                    operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """人工纠正登记；同步病例、表单和归档命名，失败时回滚。"""
    session.execute(text("BEGIN IMMEDIATE"))
    row = session.get(Schedule, sid)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "登记不存在")
    problem = _row_problem(r)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)

    if r.hospital_id:
        clash = session.execute(select(Schedule).where(
            Schedule.id != sid, Schedule.date == r.date, Schedule.room == r.room,
            Schedule.hospital_id == r.hospital_id)).scalars().first()
        if clash is not None:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "%s %s 已有住院号 %s 的登记（%s），不能重复"
                                % (r.date.isoformat(), r.room or "未填手术间",
                                   r.hospital_id, clash.name))

    case = session.get(Case, row.case_id) if row.case_id else None
    from contextlib import nullcontext
    new_pinyin = (naming.to_pinyin(r.name) if case and r.name != case.name else
                  case.name_pinyin if case else naming.to_pinyin(r.name))
    correction = correct_archive(session, case, r.date, new_pinyin, r.hospital_id) if case else nullcontext([])
    before = _schedule_dict(row)
    with correction as renamed:
        if case is not None:
            case.name, case.name_pinyin = r.name, new_pinyin
            case.hospital_id, case.surgery_date = r.hospital_id, r.date
            answers = dict(case.form_json or {})
            answers.update(name=r.name, name_pinyin=new_pinyin, hospital_id=r.hospital_id,
                           surgery_date=r.date.isoformat())
            case.form_json = answers
            case.updated_by = operator
        row.date, row.name, row.hospital_id = r.date, r.name, r.hospital_id
        _apply(row, r)
        _sync_case_details(session, row)
        after = _schedule_dict(row)
        from ..services.portal_bridge import queue_rows
        queue_rows(session, [row])
        audit(session, request, operator, "schedule.update", "schedule", sid,
              {**{k: [before[k], after[k]] for k in after if before[k] != after[k]},
               "media_renamed": renamed})
        session.commit()
    return {**after, "media_renamed": len(renamed)}


@router.delete("/schedule/{sid}")
def delete_schedule(sid: int, request: Request,
                    session: Session = Depends(get_session),
                    operator: str = Depends(get_operator)) -> Dict[str, Any]:
    row = session.get(Schedule, sid)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "登记不存在")
    if row.case_id is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "该登记已生成病例，不能删除；请改为删除病例")
    from ..services.schedule_pool import return_to_pool
    returned = return_to_pool(session, [row], operator)
    audit(session, request, operator, "schedule.delete", "schedule", sid,
          {"name": row.name, "hospital_id": row.hospital_id, "returned_to_pool": returned})
    session.delete(row)
    session.commit()
    return {"ok": True, "returned_to_pool": returned}
