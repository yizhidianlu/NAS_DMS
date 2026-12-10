"""Rename archived media as one recoverable identity correction transaction."""
import json
import os
import uuid
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import or_, select

from ..config import settings
from ..models import Case, Video
from . import naming


def _move(src, dst):
    # Hard-link then unlink is a same-volume, no-overwrite move. Media bytes are untouched.
    os.link(src, dst)
    try:
        src.unlink()
    except OSError:
        dst.unlink()
        raise


def _plan(session, case, day, pinyin, hospital_id):
    old = (case.surgery_date, case.name_pinyin, case.hospital_id)
    new = (day, pinyin, hospital_id)
    if old == new:
        return []
    groups = list(dict.fromkeys([old, new]))
    cases = session.scalars(select(Case).where(or_(*[
        (Case.surgery_date == d) & (Case.name_pinyin == p) & (Case.hospital_id == h)
        for d, p, h in groups]))).all()
    identities = {c.id: (new if c.id == case.id else (c.surgery_date, c.name_pinyin, c.hospital_id)) for c in cases}
    videos = session.scalars(select(Video).where(Video.case_id.in_(identities))
                             .order_by(Video.ingested_at, Video.id)).all()
    root = settings.videos_dir.resolve()
    result = []
    for identity in groups:
        for images in (False, True):
            entries = [v for v in videos if identities[v.case_id] == identity and v.is_image == images]
            names = naming.plan_case_filenames(*identity, [Path(v.final_name).suffix for v in entries])
            folder = root / f'{identity[0].year:04d}' / f'{identity[0].month:02d}'
            if images:
                folder /= 'images'
            for v, name in zip(entries, names):
                source = Path(v.file_path).resolve()
                target = (folder / name).resolve()
                if not source.is_relative_to(root) or not target.is_relative_to(root):
                    raise HTTPException(409, '归档路径异常，资料未修改，请联系管理员')
                if source != target:
                    if not source.is_file():
                        raise HTTPException(409, '归档文件缺失，资料未修改：' + v.final_name)
                    result.append(dict(video=v, source=source, target=target))
    sources = {str(r['source']).casefold() for r in result}
    targets = [str(r['target']).casefold() for r in result]
    if len(set(targets)) != len(targets):
        raise HTTPException(409, '归档命名冲突，资料未修改')
    for r in result:
        target = r['target']
        # Include case-insensitive checks for SMB clients and DB-only reserved paths.
        disk = next((p for p in target.parent.iterdir() if p.name.casefold() == target.name.casefold()), None) if target.parent.exists() else None
        if disk is not None and str(disk.resolve()).casefold() not in sources:
            raise HTTPException(409, '目标文件已存在，未覆盖：' + target.name)
        reserved = session.scalars(select(Video).where(Video.file_path == str(target))).all()
        if any(v.id not in {x['video'].id for x in result} for v in reserved):
            raise HTTPException(409, '目标文件名已被其他记录占用，未覆盖：' + target.name)
    return result


@contextmanager
def correct_archive(session, case, day, pinyin, hospital_id):
    """Caller updates metadata and commits inside this context; failures restore files."""
    try:
        plan = _plan(session, case, day, pinyin, hospital_id)
    except naming.NamingError as exc:
        raise HTTPException(400, str(exc))
    stage = None
    staged, finished, failures = [], [], []
    try:
        if plan:
            base = settings.videos_dir.resolve() / '.identity-edits'
            if base.is_symlink():
                raise HTTPException(409, '归档恢复目录异常，请联系管理员')
            stage = base / uuid.uuid4().hex
            stage.mkdir(parents=True)
            journal = [{ 'video_id': r['video'].id, 'source': str(r['source']),
                         'target': str(r['target']), 'staged': str(stage / str(i)) }
                       for i, r in enumerate(plan)]
            with (stage / 'recovery.json').open('x', encoding='utf8') as fh:
                json.dump(journal, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            for i, r in enumerate(plan):
                temp = stage / str(i)
                _move(r['source'], temp)
                staged.append((r, temp))
            for r, temp in staged:
                r['target'].parent.mkdir(parents=True, exist_ok=True)
                _move(temp, r['target'])
                finished.append((r, temp))
                v = r['video']
                v.file_path, v.final_name = str(r['target']), r['target'].name
                v.seq = naming.parse_filename(v.final_name)['seq']
        yield [dict(video_id=r['video'].id, before=str(r['source']), after=str(r['target'])) for r in plan]
    except Exception as exc:
        session.rollback()
        failures = []
        for r, temp in reversed(finished):
            try: _move(r['target'], temp)
            except OSError: failures.append(str(r['target']))
        for r, temp in reversed(staged):
            if not temp.exists(): continue
            try: _move(temp, r['source'])
            except OSError: failures.append(str(temp))
        if failures:
            raise HTTPException(500, '资料未保存，文件保留待管理员恢复；恢复清单：' + str(stage / 'recovery.json')) from exc
        if isinstance(exc, OSError):
            raise HTTPException(409, '归档改名失败，资料和文件已还原，请检查文件权限或占用后重试') from exc
        raise
    finally:
        try:
            if not failures and stage is not None and stage.exists() and not any(p.name != 'recovery.json' for p in stage.iterdir()):
                (stage / 'recovery.json').unlink(missing_ok=True)
                stage.rmdir()
        except OSError:
            pass  # Cleanup must not turn an already committed correction into an error.
