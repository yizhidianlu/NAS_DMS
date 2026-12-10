"""NAS file exchange; automatic identity with optional legacy-pairing compatibility."""
import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session, next_subject_code
from ..deps import audit, get_operator
from ..models import Case, PortalLink, Schedule, join_anes
from ..services import portal_bridge as bridge
from ..services.portal_protocol import MAX_BYTES, canonical, check_answers, digest, parse_file, unseal
from ..services.portal_protocol import AUTO_PROTOCOL, pack_transfer, unpack_transfer, transfer_capability, verify_transfer_row
from ..services.form_schema import load_schema
from .cases import save_case

router = APIRouter(prefix='/portal')


@router.get('/status')
def status(session: Session = Depends(get_session)):
    return dict(enabled=True, mode='manual', pairing_required=False, protocol=AUTO_PROTOCOL, pending=0, errors=[])


@router.post('/export')
def export_forms(date: dt.date, request: Request, session: Session = Depends(get_session),
                 operator: str = Depends(get_operator)):
    rows = session.scalars(select(Schedule).where(Schedule.date == date)).all()
    if not rows:
        raise HTTPException(400, '当天没有已登记病例，请先勾选并提交登记')
    if len(rows) > 500:
        raise HTTPException(400, '单次最多导出 500 例')
    bridge.queue_rows(session, rows)
    session.flush()
    links = session.scalars(select(PortalLink).where(PortalLink.schedule_id.in_([r.id for r in rows]))).all()
    identity = bridge.identity(session, create=True)
    packet = pack_transfer(dict(protocol=AUTO_PROTOCOL, kind='assignment', site=identity.site,
        form_version=load_schema()['version'], exported_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        rows=[dict(id=r.id, base=r.base_hash, capability=transfer_capability(identity.secret,identity.site,r.id,r.base_hash), **r.snapshot) for r in links]))
    if len(canonical(packet)) > MAX_BYTES:
        raise HTTPException(400, '当天表单超过 5 MiB，无法导出')
    audit(session, request, operator, 'portal.export', 'schedule', None, {'date':str(date),'count':len(rows)})
    session.commit()
    return packet


@router.post('/import')
async def import_forms(request: Request, session: Session = Depends(get_session),
                       operator: str = Depends(get_operator)):
    config = bridge.configuration()
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BYTES:
            raise HTTPException(413, '表单文件不能超过 5 MiB')
    try:
        envelope = parse_file(raw)
        automatic = isinstance(envelope,dict) and isinstance(envelope.get('payload'),dict) and envelope['payload'].get('protocol')==AUTO_PROTOCOL
        if automatic:
            payload=unpack_transfer(envelope,'return')
            identity=bridge.identity(session)
            if identity is None:
                raise ValueError('请先从本机导出待填表单，再导入网站填写后的文件')
        else:
            if len(config['key'])<32 or len(config['site'])<16:
                raise ValueError('这是旧版配对文件，请保留原配对配置或重新导出新版待填表单')
            payload = unseal(envelope, config['key'], 'return')
            if payload.get('site') != config['site']:
                raise ValueError('该文件属于另一套 NAS，不能导入')
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc))
    out = dict(imported=0, duplicates=0, errors=[], items=[])
    for index, item in enumerate(payload['rows'], 1):
        try:
            if automatic:
                if item.get('site')!=identity.site:
                    raise ValueError('该病例属于另一套 NAS，不能导入')
                capability=transfer_capability(identity.secret,identity.site,item['id'],item.get('base'))
                verify_transfer_row(item,capability,payload['form_version'])
            link = session.get(PortalLink, item['id'])
            if not link or link.schedule_id is None:
                raise ValueError('对应登记已删除或不属于当前 NAS')
            row = session.get(Schedule, link.schedule_id)
            receipt = digest(item)
            if link.imported_hash == receipt:
                out['duplicates'] += 1
                continue
            current = bridge.snapshot(session, row)
            if item.get('base') != digest(current):
                raise ValueError('NAS 登记或表单已修改，未覆盖；请先核对并重新导出待填表单')
            answers = check_answers(item.get('answers'))
            info = current['info']
            for field in ('name', 'name_pinyin', 'surgery_date'):
                if answers.get(field) != info[field]:
                    raise ValueError('病例身份字段不一致：' + field)
            if info['hospital_id'] and answers.get('hospital_id') != info['hospital_id']:
                raise ValueError('住院号与 NAS 原文不一致，未覆盖')
            if not row.case_id:
                case = Case(subject_code=next_subject_code(session, row.date), name=row.name,
                    name_pinyin=info['name_pinyin'], hospital_id=info['hospital_id'],
                    surgery_date=row.date, surgery_name=row.surgery_name, room=row.room,
                    second_line=row.second_line, first_line=row.first_line,
                    anesthesiologist=join_anes(row.second_line, row.first_line),
                    created_by=operator, updated_by=operator, form_json={})
                session.add(case)
                session.flush()
                row.case_id = case.id
            if not row.hospital_id and answers.get('hospital_id'):
                row.hospital_id = answers['hospital_id']
            # save_case commits the form, receipt, new case and audit together.
            link.imported_hash = receipt
            audit(session, request, operator, 'portal.import', 'schedule', row.id,
                  {'portal_editor': item.get('editor'), 'revision': item.get('revision')})
            saved = save_case(row.case_id, request, answers, session, operator)
            bridge.queue_rows(session, [row])
            session.commit()
            out['imported'] += 1
            out['items'].append(dict(row=index, name=row.name, case_id=saved['id'],
                                     missing=len(saved['errors'])))
        except (ValueError, TypeError, HTTPException) as exc:
            session.rollback()
            out['errors'].append(dict(row=index, message=exc.detail if isinstance(exc, HTTPException) else str(exc)))
    return out
