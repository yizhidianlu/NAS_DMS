"""Date-scoped pending registration lists, with compare-and-swap writes."""
import datetime as dt
import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_session
from ..deps import audit, get_operator
from ..models import ScheduleDraft
from ..services.schedule_pool import remember_order
from ..services.preop_basics import PreopBasics

router = APIRouter(prefix='/schedule/draft')
MAX_BYTES = 5 * 1024 * 1024


class DraftRow(BaseModel):
    model_config = ConfigDict(extra='forbid')
    room: Annotated[str, Field(max_length=128)] = ''
    name: Annotated[str, Field(max_length=256)] = ''
    hospital_id: Annotated[str, Field(max_length=1024)] = ''
    surgery_name: Annotated[str, Field(max_length=4096)] = ''
    second_line: Annotated[str, Field(max_length=256)] = ''
    first_line: Annotated[str, Field(max_length=256)] = ''
    notes: Annotated[list[Annotated[str, Field(max_length=1024)]], Field(max_length=30)] = []
    registered: StrictBool = False
    selected: StrictBool = False
    prefill: PreopBasics = PreopBasics()


class DraftIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: Annotated[int, Field(strict=True, ge=0)]
    rows: Annotated[list[DraftRow], Field(max_length=2000)]


class RegisterIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: Annotated[int, Field(strict=True, ge=1)]
    indices: Annotated[list[Annotated[int, Field(strict=True, ge=0)]], Field(min_length=1, max_length=2000)]


def conflict():
    return HTTPException(409, '其他窗口已修改这一天的待登记列表。本页内容仍保留，请核对后重新加载已保存列表。')


@router.get('')
def get_draft(date: dt.date, session: Session = Depends(get_session)):
    row = session.get(ScheduleDraft, date)
    return dict(date=date.isoformat(), revision=row.revision if row else 0,
                rows=row.rows if row else [])


@router.put('')
def save_draft(date: dt.date, body: DraftIn, request: Request,
               session: Session = Depends(get_session), operator: str = Depends(get_operator)):
    rows = [r.model_dump(exclude_none=True) for r in body.rows]
    if len(json.dumps(rows, ensure_ascii=False).encode('utf8')) > MAX_BYTES:
        raise HTTPException(413, '待登记列表超过 5 MiB，请分批处理')
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    if body.revision == 0:
        session.add(ScheduleDraft(date=date, revision=1, rows=rows,
                                  updated_by=operator, updated_at=now))
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise conflict()
    else:
        result = session.execute(update(ScheduleDraft).where(
            ScheduleDraft.date == date, ScheduleDraft.revision == body.revision).values(
            revision=body.revision + 1, rows=rows, updated_by=operator, updated_at=now))
        if result.rowcount != 1:
            session.rollback()
            raise conflict()
    remember_order(session, date, rows)
    audit(session, request, operator, 'schedule.draft.save', 'schedule_draft', date.isoformat(),
          dict(rows=len(rows), revision=body.revision + 1))
    session.commit()
    return dict(date=date.isoformat(), revision=body.revision + 1)


@router.post('/register', status_code=201)
def register_draft(date: dt.date, body: RegisterIn, request: Request,
                   session: Session = Depends(get_session), operator: str = Depends(get_operator)):
    """Registration and removal of successful rows commit together."""
    from .meta import ScheduleIn, register_schedule_rows

    if len(set(body.indices)) != len(body.indices):
        raise HTTPException(400, '同一病例不能在一次提交中重复选择')
    result = session.execute(update(ScheduleDraft).where(
        ScheduleDraft.date == date, ScheduleDraft.revision == body.revision).values(
        revision=body.revision + 1, updated_by=operator,
        updated_at=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)))
    if result.rowcount != 1:
        session.rollback()
        raise conflict()
    draft = session.get(ScheduleDraft, date)
    if any(i >= len(draft.rows) or not draft.rows[i]['selected'] for i in body.indices):
        raise HTTPException(400, '只能提交当前待登记列表中已勾选的病例，请核对后重试')
    try:
        rows = [ScheduleIn.model_validate(dict(draft.rows[i], date=date)) for i in body.indices]
    except ValidationError:
        raise HTTPException(422, '登记字段格式不正确，请核对姓名、住院号和医生')
    remember_order(session, date, draft.rows)
    registered = register_schedule_rows(rows, request, session, operator)
    failed = {body.indices[e['row'] - 1] for e in registered['errors']}
    successful = set(body.indices) - failed
    draft.rows = [row for i, row in enumerate(draft.rows) if i not in successful]
    audit(session, request, operator, 'schedule.draft.register', 'schedule_draft', date.isoformat(),
          dict(remaining=len(draft.rows), revision=body.revision + 1))
    session.commit()
    return dict(registered, draft=dict(revision=draft.revision, rows=draft.rows))
