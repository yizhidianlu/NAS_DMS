"""Offline form handoff mappings. This module performs no network requests."""
import os
import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from ..models import Case, PortalIdentity, PortalLink, Schedule
from . import naming
from .portal_protocol import digest, form_keys


def configuration():
    return dict(key=os.environ.get('ENTTI_PORTAL_KEY', ''), site=os.environ.get('ENTTI_PORTAL_SITE_ID', ''))


def configured():
    return True  # Manual file exchange no longer needs administrator pairing.


def identity(session, create=False):
    if create:
        session.execute(insert(PortalIdentity).values(id=1, site=str(uuid.uuid4()),
            secret=secrets.token_urlsafe(48)).on_conflict_do_nothing(index_elements=['id']))
    return session.get(PortalIdentity, 1)


def snapshot(session, row):
    case = session.get(Case, row.case_id) if row.case_id else None
    info = dict(name=row.name, name_pinyin=case.name_pinyin if case else naming.to_pinyin(row.name),
                hospital_id=case.hospital_id if case and case.hospital_id is not None else row.hospital_id,
                surgery_date=row.date.isoformat(), room=row.room, surgery_name=row.surgery_name,
                second_line=row.second_line, first_line=row.first_line)
    answers = {k: v for k, v in (case.form_json or {}).items() if k in form_keys()} if case else dict(row.prefill or {})
    answers.update({k: info[k] for k in ('name', 'name_pinyin', 'hospital_id', 'surgery_date')})
    return dict(info=info, answers=answers, case_id=row.case_id,
                pinyin_locked=bool(case and case.pinyin_locked))


def queue_rows(session, rows):
    seen=set()
    for row in rows:
        if row.id in seen:
            continue
        seen.add(row.id)
        current = snapshot(session, row)
        link = session.scalar(select(PortalLink).where(PortalLink.schedule_id == row.id))
        if link is None:
            link = PortalLink(id=str(uuid.uuid4()), schedule_id=row.id, base_hash=digest(current),
                              snapshot=current, pending=True)
            session.add(link)
        elif digest(current) != link.base_hash:
            link.base_hash, link.snapshot, link.pending = digest(current), current, True
            link.last_error = None


