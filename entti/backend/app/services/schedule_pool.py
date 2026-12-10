"""Return removed registrations to their date's pending pool in the same transaction."""
import datetime as dt
import json
import re
from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import update

from ..models import ScheduleDraft, SchedulePoolOrder


FIELDS = ('room', 'name', 'hospital_id', 'surgery_name', 'second_line', 'first_line')


def _room_key(value):
    text = re.sub(r"\s+", "", value or "").upper()
    return re.sub(r"\d+", lambda m: str(int(m.group())), text)


def _same_patient(left, right):
    if _room_key(left.get('room', '')) != _room_key(right.get('room', '')):
        return False
    a, b = left.get('hospital_id', ''), right.get('hospital_id', '')
    if a.strip() and b.strip():
        return a == b
    return bool(left.get('name', '').strip()) and left.get('name', '').strip() == right['name'].strip()


def remember_order(session, day, rows):
    record = session.get(SchedulePoolOrder, day)
    history = list(record.rows) if record else []
    for row in rows:
        if not any(str(row.get(k) or '').strip() for k in FIELDS):
            continue
        if not any(_same_patient(old, row) for old in history):
            history.append({k: row.get(k, '') for k in ('room', 'name', 'hospital_id')})
    if record is None:
        session.add(SchedulePoolOrder(date=day, rows=history))
    else:
        record.rows = history
    return history


def sort_pool(session, day, rows):
    record = session.get(SchedulePoolOrder, day)
    history = record.rows if record else []
    def key(row):
        room = (row.get('room') or '').strip().upper()
        natural = tuple((1, int(v)) if v.isdigit() else (0, v) for v in re.split(r'(\d+)', room))
        matches = [i for i, old in enumerate(history) if _same_patient(old, row)]
        return (not bool(room), natural, matches[0] if len(matches) == 1 else len(history))
    return sorted(rows, key=key)


def return_to_pool(session, registrations, operator, case=None):
    """Caller commits/rolls back pool updates together with registration deletion.

    UPDATE obtains the SQLite write lock before reading JSON, so concurrent saves
    cannot be lost. Every changed date advances its optimistic revision.
    """
    grouped = defaultdict(list)
    for row in registrations:
        values = {key: getattr(row, key) or '' for key in FIELDS}
        values['prefill'] = dict(row.prefill or {})
        if case is not None and not values['hospital_id']:
            values['hospital_id'] = case.hospital_id or ''
        grouped[row.date].append(dict(values, notes=[], registered=False, selected=False))
    for day, returned in grouped.items():
        now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
        result = session.execute(update(ScheduleDraft).where(ScheduleDraft.date == day).values(
            revision=ScheduleDraft.revision + 1, updated_by=operator, updated_at=now))
        if result.rowcount:
            draft = session.get(ScheduleDraft, day, populate_existing=True)
        else:
            draft = ScheduleDraft(date=day, revision=1, rows=[], updated_by=operator, updated_at=now)
            session.add(draft)
        # Remove only empty input placeholders; never drop another patient's row.
        pending = [dict(r) for r in draft.rows if any(str(r.get(k) or '').strip() for k in FIELDS)]
        for row in returned:
            matches = [i for i, existing in enumerate(pending) if _same_patient(existing, row)]
            if len(matches) == 1:
                # A pending update may contain unsent edits. Keep those edits;
                # backfill only the ID if it was missing, and require reselection.
                index = matches[0]
                existing = pending[index]
                if not existing.get('hospital_id', '').strip():
                    existing['hospital_id'] = row['hospital_id']
                existing['prefill'] = {**row['prefill'], **existing.get('prefill', {})}
                existing.update(selected=False, registered=False)
            else:
                pending.append(row)
        if len(pending) > 2000 or len(json.dumps(pending, ensure_ascii=False).encode('utf8')) > 5 * 1024 * 1024:
            raise HTTPException(409, '当日待登记池已满，无法退回；登记未删除，请先整理待登记列表')
        draft.rows = sort_pool(session, day, pending)
    return sum(map(len, grouped.values()))
