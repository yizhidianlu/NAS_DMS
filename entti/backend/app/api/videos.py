"""收件箱、入库、视频播放与缩略图。"""

from __future__ import annotations

import datetime as dt
import hashlib
import shutil
import uuid
from urllib.parse import quote
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from ..config import settings
from ..db import get_session
from ..deps import audit, get_operator
from ..models import Video, Case
from ..services import ingest as ingest_svc
from ..services import media
from ..services import media_identity
from ..media_types import is_image_name

router = APIRouter()


@router.get("/inbox")
def list_inbox(probe: bool = True) -> Dict[str, Any]:
    items = ingest_svc.list_inbox(probe_files=probe)
    return {"dir": str(settings.inbox_dir), "count": len(items), "items": items}


@router.delete("/inbox")
def delete_inbox_file(request: Request, rel_path: str = Query(..., min_length=1),
                      session: Session = Depends(get_session),
                      operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """同卷原子移动到隐藏回收目录，不触碰已归档文件。"""
    try:
        src = ingest_svc._inbox_file(rel_path)
    except ingest_svc.IngestError as exc:
        raise HTTPException(400, str(exc))
    root = settings.inbox_dir.resolve()
    trash = root / ".trash"
    if trash.is_symlink() or (trash.exists() and not trash.is_dir()):
        raise HTTPException(409, "收件箱回收目录异常，请联系管理员")
    dest = trash / uuid.uuid4().hex / src.relative_to(root)
    try:
        dest.parent.mkdir(parents=True, exist_ok=False)
        src.rename(dest)
    except OSError as exc:
        raise HTTPException(409, "未能移入回收目录：" + ingest_svc.os_reason(exc))
    try:
        audit(session, request, operator, "inbox.delete", "inbox", rel_path,
              {"original_path": str(src), "moved_to": str(dest)})
        session.commit()
    except Exception:
        session.rollback()
        # 不覆盖删除期间可能重新上传的同名文件；回收副本始终保留。
        if not src.exists():
            try:
                dest.rename(src)
            except OSError:
                raise HTTPException(500, "记录操作失败，文件仍保留在回收目录：" + str(dest))
        raise HTTPException(500, "记录操作失败，请刷新收件箱确认；文件未被永久删除")
    return {"ok": True, "moved_to": str(dest), "note": "文件已移入收件箱回收目录"}


@router.post("/inbox/upload", status_code=status.HTTP_201_CREATED)
async def upload_video(request: Request,
                       filename: str = Query(..., max_length=255),
                       session: Session = Depends(get_session),
                       operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """网页直传：请求体就是视频文件本身（application/octet-stream），不走 multipart。

    边收边写盘、边算 SHA-256，内存占用与文件大小无关——NAS 只有 4 GB。
    先写进 inbox/.uploading/ 的半成品，传完整才原子地放进收件箱，
    所以「视频入库」页永远不会扫到传了一半的文件。
    """
    try:
        safe_name = ingest_svc.safe_upload_name(filename)
    except ingest_svc.IngestError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    declared = request.headers.get("content-length")
    declared_n = int(declared) if declared and declared.isdigit() else None
    image_file = is_image_name(safe_name)
    max_bytes = min(settings.upload_max_bytes, settings.image_upload_max_bytes) if image_file else settings.upload_max_bytes
    if declared_n is not None and declared_n > max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            "文件超过单个上限 %d MB" % (max_bytes // 1024 // 1024))
    free = shutil.disk_usage(str(settings.inbox_dir)).free
    if free - (declared_n or 0) < settings.upload_min_free_bytes:
        raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE,
                            "NAS 剩余空间不足，已拒绝上传，请联系管理员")

    ingest_svc.cleanup_stale_parts()
    part = ingest_svc.upload_tmp_dir() / ("%s.part" % uuid.uuid4().hex)
    digest = hashlib.sha256()
    size = 0
    try:
        with open(part, "wb") as fh:
            async for chunk in request.stream():
                if not chunk:
                    continue
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        "文件超过单个上限 %d MB" % (max_bytes // 1024 // 1024))
                digest.update(chunk)
                fh.write(chunk)
    except ClientDisconnect:
        part.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "上传中断，请重新上传")
    except BaseException:
        part.unlink(missing_ok=True)
        raise

    if size == 0:
        part.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "文件为空")

    if image_file:
        info = media.probe_image(part, Path(safe_name).suffix)
        if not info.get("available"):
            part.unlink(missing_ok=True)
            raise HTTPException(status.HTTP_400_BAD_REQUEST, info.get("error", "图片无法读取"))

    sha = digest.hexdigest()
    dup = session.execute(select(Video).where(Video.sha256 == sha)).scalars().first()
    if dup is not None:
        part.unlink(missing_ok=True)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "该文件与已入库的 %s 内容完全相同（SHA-256 一致）。如绑定错误，请打开原病例，单独删除该文件后重新上传" % dup.final_name,
            headers={"X-ENTTI-Duplicate-Case": str(dup.case_id),
                     "X-ENTTI-Duplicate-Media": str(dup.id),
                     "X-ENTTI-Duplicate-Date": dup.case.surgery_date.isoformat()})

    try:
        dest = ingest_svc.finalize_upload(part, safe_name)
    except ingest_svc.IngestError as exc:
        part.unlink(missing_ok=True)
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))

    rel = dest.relative_to(settings.inbox_dir).as_posix()
    audit(session, request, operator, "video.upload", "inbox", rel,
          {"original_name": filename, "size": size, "sha256": sha})
    session.commit()
    return {"rel_path": rel, "name": dest.name, "size": size, "sha256": sha,
            "media_type": "image" if image_file else "video",
            "renamed": dest.name != safe_name}


class IngestIn(BaseModel):
    rel_path: str
    case_id: int
    recorded_at: Optional[dt.datetime] = None
    expected_surgery_date: Optional[dt.date] = None


def check_binding_date(body: IngestIn, session: Session) -> None:
    if body.expected_surgery_date is not None:
        case = session.get(Case, body.case_id)
        if case is None:
            raise HTTPException(404, "病例不存在，请重新选择")
        if case.surgery_date != body.expected_surgery_date:
            raise HTTPException(409, "病例手术日期与选择的入库日期不一致，请重新选择病例并核对日期")


@router.post("/inbox/preview")
def preview(body: IngestIn, session: Session = Depends(get_session)) -> Dict[str, Any]:
    check_binding_date(body, session)
    try:
        return ingest_svc.preview(session, body.rel_path, body.case_id)
    except ingest_svc.IngestError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/inbox/ingest", status_code=status.HTTP_201_CREATED)
def do_ingest(body: IngestIn, request: Request,
              session: Session = Depends(get_session),
              operator: str = Depends(get_operator)) -> Dict[str, Any]:
    check_binding_date(body, session)
    try:
        result = ingest_svc.ingest(session, body.rel_path, body.case_id,
                                   operator=operator, recorded_at=body.recorded_at)
    except ingest_svc.IngestError as exc:
        session.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    audit(session, request, operator, "video.ingest", "video", result["video_id"],
          {"case_id": body.case_id, "final_name": result["final_name"],
           "original_name": body.rel_path, "renamed": result["renamed"],
           "qc_flags": [f["code"] for f in result["qc_flags"]]})
    session.commit()
    return result


# --- 播放与缩略图 -----------------------------------------------------------
#
# NAS 上由 nginx 直接以 sendfile 提供 /videos，不经过这里；
# 这两个接口是本地开发与容错路径。

NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"}


def media_record(video_id, session, case_id=None, sha256=None):
    v = session.get(Video, video_id)
    if v is None:
        raise HTTPException(404, "文件记录不存在，请刷新病例", headers=NO_CACHE)
    if (case_id is not None and v.case_id != case_id) or (sha256 is not None and v.sha256 != sha256):
        raise HTTPException(410, "文件记录已变化，请刷新病例后重新播放", headers=NO_CACHE)
    return v


def checked_path(v):
    p = Path(v.file_path).resolve()
    if not p.is_relative_to(settings.videos_dir.resolve()):
        raise HTTPException(409, "归档文件路径异常，请联系管理员核对", headers=NO_CACHE)
    try:
        digest = media_identity.file_digest(p)
    except (OSError, ValueError):
        raise HTTPException(409, "归档文件缺失或无法稳定读取，请核对原文件", headers=NO_CACHE)
    if digest != v.sha256:
        raise HTTPException(409, "归档文件内容与入库记录不一致，已停止播放，请核对原文件", headers=NO_CACHE)
    return p


@router.get("/videos/{video_id}/file")
def video_file(video_id: int, request: Request, case_id: Optional[int] = None,
               sha256: Optional[str] = None, session: Session = Depends(get_session)):
    v = media_record(video_id, session, case_id, sha256)
    p = checked_path(v)
    image_mime = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
                  '.webp': 'image/webp', '.bmp': 'image/bmp'}
    response = FileResponse(p, filename=v.final_name, headers=NO_CACHE,
                            media_type=image_mime.get(p.suffix.lower()) if v.is_image else None)
    # The nginx proxy overwrites this header; direct API tests/dev keep FileResponse.
    if request.headers.get('x-entti-accel') == '1':
        headers = dict(response.headers)
        headers['X-Accel-Redirect'] = '/_entti_media/' + quote(p.relative_to(settings.videos_dir.resolve()).as_posix(), safe='/')
        return Response(headers=headers)
    return response


@router.get("/videos/{video_id}/thumbnail")
def video_thumb(video_id: int, case_id: Optional[int] = None, sha256: Optional[str] = None,
                session: Session = Depends(get_session)):
    v = media_record(video_id, session, case_id, sha256)
    source = checked_path(v)
    p = settings.thumbs_dir / (("image-" if v.is_image else "video-") + v.sha256 + '.jpg')
    # Legacy filename-based posters can belong to replaced media. Regenerate once.
    if not p.is_file():
        tmp = p.with_name('.' + uuid.uuid4().hex + '.jpg')
        try:
            if not media.make_thumbnail(source, tmp):
                raise HTTPException(404, "无缩略图", headers=NO_CACHE)
            tmp.replace(p)
        finally:
            tmp.unlink(missing_ok=True)
    return FileResponse(p, headers=NO_CACHE)


@router.post("/videos/{video_id}/verify")
def verify_video(video_id: int, case_id: Optional[int] = None, sha256: Optional[str] = None,
                 session: Session = Depends(get_session), operator: str = Depends(get_operator)):
    v = media_record(video_id, session, case_id, sha256)
    p = Path(v.file_path).resolve()
    if not p.is_relative_to(settings.videos_dir.resolve()):
        raise HTTPException(409, "归档文件路径异常", headers=NO_CACHE)
    try:
        digest = media_identity.file_digest(p, fresh=True)
        meta = media.probe(p)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, "无法核对原文件：%s" % exc, headers=NO_CACHE)
    return {"matches": digest == v.sha256, "recorded_duration": v.duration,
            "actual_duration": meta.get('duration'), "available": meta.get('available', False),
            "recorded_sha256": v.sha256, "actual_sha256": digest}


@router.delete("/videos/{video_id}")
def delete_video(video_id: int, request: Request,
                 session: Session = Depends(get_session),
                 operator: str = Depends(get_operator)) -> Dict[str, Any]:
    """删除一段已归档视频。危险操作：文件移到 data/trash 而不是真删，
    留 30 天由管理员清理——临床数据没有「手滑」的余地。"""
    v = session.get(Video, video_id)
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "视频记录不存在")

    trash = settings.data_dir / "trash"
    src = Path(v.file_path)
    moved = None
    if src.is_file():
        moved = trash / ("%s_%s__%s" % (dt.datetime.now().strftime("%Y%m%d%H%M%S"), uuid.uuid4().hex, src.name))
        try:
            trash.mkdir(parents=True, exist_ok=True)
            # videos 与 data 是两个挂载点，不能直接 rename，见 ingest_svc.move_file
            ingest_svc.move_file(src, moved, sha256=v.sha256)
        except OSError as exc:
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR,
                                "移入回收目录失败，视频原样保留：%s" % ingest_svc.os_reason(exc))

    try:
        audit(session, request, operator, "video.delete", "video", video_id,
              {"final_name": v.final_name, "case_id": v.case_id,
               "moved_to": str(moved) if moved else None})
        case = v.case
        session.delete(v)
        session.flush()
        left = session.execute(select(func.count()).select_from(Video)
                               .where(Video.case_id == case.id)).scalar_one()
        if left == 0:
            case.pinyin_locked = False
        session.commit()
    except Exception:
        session.rollback()
        if moved and moved.is_file():
            try:
                ingest_svc.move_file(moved, src)
            except OSError:
                raise HTTPException(500, "删除未完成，文件保留在回收目录，请联系管理员恢复：%s" % moved)
        raise HTTPException(500, "删除未完成，原文件和记录已保留，请刷新后重试")
    return {"ok": True, "moved_to": str(moved) if moved else None,
            "note": "文件已移入回收目录，未真正删除"}
