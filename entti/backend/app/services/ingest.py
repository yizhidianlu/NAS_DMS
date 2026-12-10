"""视频入库：从 inbox 收件箱到 videos 归档。

流程（方案 §4.1 A3）：
    列出 inbox → 绑定病例 → 预览文件名 → 确认 → 哈希判重 → 归档 → 写库 → 审计

最容易出错的一步是「一例从单段变多段」：单段时文件名不带后缀，出现第二段时
第一段必须回改为 _1，否则会留下一个不带后缀的孤儿文件。plan_names() 负责
算出完整的重命名计划，apply 时连同旧文件一起改。
"""

from __future__ import annotations

import datetime as dt
import errno
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Case, Video
from ..media_types import is_image_name
from . import media, naming


class IngestError(RuntimeError):
    """入库无法继续，消息直接展示给录入员。"""


# --- 收件箱 -----------------------------------------------------------------

UPLOAD_DIR_NAME = ".uploading"


def _hidden(rel: Path) -> bool:
    """不该出现在收件箱列表里的路径：

    · `.uploading/` —— 网页直传的半成品，传完才会原子地移出来
    · 其他点开头的文件/目录 —— 各类系统和编辑器的隐藏文件
    · `@eaDir` / `#recycle` / `#snapshot` —— 群晖自动生成的索引、回收站、快照目录
    """
    return any(part.startswith((".", "@", "#")) for part in rel.parts)

_probe_cache: Dict[tuple, Dict[str, Any]] = {}


def _cached_probe(path: Path) -> Dict[str, Any]:
    st = path.stat()
    key = (str(path), st.st_size, int(st.st_mtime))
    if key not in _probe_cache:
        if len(_probe_cache) > 512:
            _probe_cache.clear()
        _probe_cache[key] = media.probe(path)
    return _probe_cache[key]


def list_inbox(probe_files: bool = True) -> List[Dict[str, Any]]:
    """列出收件箱里的视频文件，按修改时间倒序（最近拷进来的排最前）。"""
    root = settings.inbox_dir
    items: List[Dict[str, Any]] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in settings.media_extensions:
            continue
        if _hidden(p.relative_to(root)):
            continue
        st = p.stat()
        rec = {
            "rel_path": p.relative_to(root).as_posix(),
            "name": p.name,
            "media_type": "image" if is_image_name(p.name) else "video",
            "size": st.st_size,
            "modified_at": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }
        if probe_files:
            meta = _cached_probe(p)
            rec["meta"] = meta
            flags, playable = media.inspect_media(meta, p.suffix)
            rec["qc_flags"] = flags
            rec["playable"] = playable
        items.append(rec)
    items.sort(key=lambda r: r["modified_at"], reverse=True)
    return items


def _inbox_file(rel_path: str) -> Path:
    root = settings.inbox_dir.resolve()
    p = (root / rel_path).resolve()
    if not p.is_relative_to(root):          # 防止 ../ 逃逸，包括相同路径前缀的相邻目录
        raise IngestError("非法的文件路径")
    if _hidden(p.relative_to(root)):
        raise IngestError("该文件还在上传中或属于系统目录，不能入库")
    if not p.is_file():
        raise IngestError("文件不存在或已被移走：%s" % rel_path)
    if p.suffix.lower() not in settings.media_extensions:
        raise IngestError("不支持的文件类型")
    return p


# --- 命名计划 ---------------------------------------------------------------

def _group_videos(session: Session, case: Case, images: bool = False) -> List[Video]:
    """同一 (日期+拼音+住院号) 组下的所有视频——跨病例，因为同一患者
    同一天可能有两次插管，序号要在整组内连续分配。"""
    sibling_cases = session.execute(
        select(Case.id).where(
            Case.surgery_date == case.surgery_date,
            Case.name_pinyin == case.name_pinyin,
            Case.hospital_id == case.hospital_id,
        )).scalars().all()
    if not sibling_cases:
        return []
    return list(session.execute(
        select(Video).where(Video.case_id.in_(sibling_cases), Video.is_image == images)
        .order_by(Video.ingested_at, Video.id)).scalars().all())


def plan_names(session: Session, case: Case, new_ext: str) -> Dict[str, Any]:
    """算出加入一个新文件后，这一组视频应有的全部文件名。

    返回 {'new_name', 'renames': [(video_id, 旧名, 新名)], 'total'}。
    renames 通常为空；只有在从单段变多段时，才会包含第一段的回改。
    """
    existing = _group_videos(session, case, images=is_image_name('file.' + new_ext.lstrip('.')))
    exts = [Path(v.final_name).suffix.lstrip(".") for v in existing]
    exts.append(new_ext.lstrip("."))

    planned = naming.plan_case_filenames(
        case.surgery_date, case.name_pinyin, case.hospital_id, exts)

    renames = []
    for v, want in zip(existing, planned[:-1]):
        if v.final_name != want:
            renames.append({"video_id": v.id, "from": v.final_name, "to": want})
    return {"new_name": planned[-1], "renames": renames, "total": len(planned)}


def _require_hospital_id(case: Case) -> None:
    """住院号是文件名的一部分。日间病人登记时可以空着，但入库前必须补上。

    放在算哈希之前检查——几个 GB 的文件算一遍 SHA-256 要好几秒，没必要白等。
    """
    if not (case.hospital_id or "").strip():
        raise IngestError(
            "「%s」还没有住院号，文件名无法生成。"
            "请先打开该病例的表单补填住院号并保存，再回来入库。" % case.name)


def preview(session: Session, rel_path: str, case_id: int) -> Dict[str, Any]:
    """确认前给录入员看的预览：最终文件名、是否触发回改、预览兼容性、是否重复。"""
    src = _inbox_file(rel_path)
    case = session.get(Case, case_id)
    if case is None:
        raise IngestError("病例不存在")
    _require_hospital_id(case)
    if not case.name_pinyin:
        raise IngestError("该病例尚未确定姓名拼音，无法生成文件名")

    meta = _cached_probe(src)
    if is_image_name(src.name) and not meta.get("available"):
        raise IngestError(meta.get("error", "图片无法读取"))
    try:
        plan = plan_names(session, case, meta.get("actual_suffix", src.suffix))
    except naming.NamingError as exc:
        raise IngestError(str(exc))

    flags, playable = media.inspect_media(meta, src.suffix)
    try:
        digest = media.sha256_of(src)
    except OSError as exc:
        raise IngestError("读取收件箱里的文件失败：%s" % os_reason(exc))
    dup = session.execute(
        select(Video).where(Video.sha256 == digest)).scalars().first()

    return {
        "rel_path": rel_path,
        "media_type": "image" if is_image_name(src.name) else "video",
        "case_id": case.id,
        "case_label": "%s · %s · %s" % (case.name, case.hospital_id,
                                        case.surgery_date.isoformat()),
        "new_name": plan["new_name"],
        "renames": plan["renames"],
        "meta": meta,
        "qc_flags": flags,
        "playable": playable,
        "sha256": digest,
        "duplicate_of": None if dup is None else {
            "video_id": dup.id, "case_id": dup.case_id, "final_name": dup.final_name},
    }


# --- 跨挂载点搬文件 ---------------------------------------------------------
#
# 收件箱、归档区、数据区在容器里是三个独立的挂载点，跨挂载点 rename 一律失败（EXDEV），
# 只能复制再删。这里刻意不用 shutil.move：它退回复制时用 copy2，会把源文件的权限位
# chmod 到新文件上——群晖开了 Windows ACL 的共享文件夹里，chmod 要么被拒（EPERM，
# 入库当场失败，还在归档区留下一份副本），要么冲掉新文件从目标目录继承来的 ACL。
# 归档文件只应继承目标目录的权限，所以只拷内容。

def os_reason(exc: OSError) -> str:
    """把文件操作错误翻成录入员和管理员都看得懂的一句话，保留原始信息便于排查。"""
    kind = {errno.EACCES: "没有权限", errno.EPERM: "操作被拒绝（权限不足）",
            errno.ENOSPC: "磁盘空间不足", errno.EROFS: "目录是只读的",
            errno.ENOENT: "文件不存在或已被移走"}.get(exc.errno, "文件操作失败")
    where = " · %s" % exc.filename if getattr(exc, "filename", None) else ""
    return "%s（%s%s）" % (kind, exc.strerror or exc, where)


def move_file(src: Path, dest: Path, sha256: Optional[str] = None) -> None:
    """把 src 移成 dest，绝不覆盖。

    跨挂载点时先复制到目标目录里的隐藏临时文件、落盘、核对大小（给了 sha256 就再核对
    校验值），然后原子改名，最后才删源文件。任何一步失败：dest 不会出现，src 原样保留。
    """
    if dest.exists():
        raise FileExistsError(errno.EEXIST, "目标已存在", str(dest))
    try:
        os.rename(src, dest)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    tmp = dest.with_name(".%s.%s.part" % (dest.name, uuid.uuid4().hex[:8]))
    try:
        shutil.copyfile(src, tmp)                 # 只拷内容；Linux 上走 sendfile
        with open(tmp, "rb+") as fh:
            os.fsync(fh.fileno())                 # 确认落盘，之后才能删源文件
        if tmp.stat().st_size != src.stat().st_size:
            raise OSError(errno.EIO, "复制后大小不一致", str(dest))
        if sha256 and media.sha256_of(tmp) != sha256:
            raise OSError(errno.EIO, "复制后校验值不一致", str(dest))
        os.rename(tmp, dest)                      # 同一目录内改名，原子
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    try:
        st = src.stat()
        os.utime(dest, ns=(st.st_atime_ns, st.st_mtime_ns))   # 保留原来的修改时间，失败无妨
    except OSError:
        pass
    try:
        src.unlink()
    except OSError:
        dest.unlink(missing_ok=True)              # 源文件删不掉就撤回，免得一份文件两处都有
        raise


# --- 归档 -------------------------------------------------------------------

def _archive_dir(case: Case, images: bool = False) -> Path:
    d = settings.videos_dir / ("%04d" % case.surgery_date.year) / ("%02d" % case.surgery_date.month)
    if images:
        d = d / "images"       # photos have their own sequence, never rename video segments
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise IngestError("无法创建归档目录：%s" % os_reason(exc))
    return d


def _is_orphan_copy(session: Session, dest: Path, digest: str) -> bool:
    """归档目标已存在、库里却没有它的记录、而且内容与待入库文件一字不差——
    那就是之前某次入库中途失败留下的完整副本，可以直接接管。"""
    if session.execute(select(Video.id).where(Video.file_path == str(dest))).first():
        return False
    try:
        return media.sha256_of(dest) == digest
    except OSError:
        return False


def ingest(session: Session, rel_path: str, case_id: int,
           operator: Optional[str] = None,
           recorded_at: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """把 inbox 里的一个文件归档到 videos 并写入数据库。"""
    # Reserve the SQLite writer before reading identity or moving files, so a
    # simultaneous registration correction cannot use an old naming plan.
    from sqlalchemy import update
    session.execute(update(Case).where(Case.id == case_id).values(id=Case.id))
    src = _inbox_file(rel_path)
    case = session.get(Case, case_id, populate_existing=True)
    if case is None:
        raise IngestError("病例不存在")
    _require_hospital_id(case)

    image_file = is_image_name(src.name)
    archive_suffix = src.suffix
    if image_file:
        image_meta = media.probe_image(src)       # revalidate even when preview was skipped
        if not image_meta.get("available"):
            raise IngestError(image_meta.get("error", "图片无法读取"))
        archive_suffix = image_meta["actual_suffix"]

    try:
        digest = media.sha256_of(src)
    except OSError as exc:
        raise IngestError("读取收件箱里的文件失败：%s" % os_reason(exc))
    dup = session.execute(select(Video).where(Video.sha256 == digest)).scalars().first()
    if dup is not None:
        raise IngestError(
            "该文件与已入库的 %s 内容完全相同（SHA-256 一致），已跳过。"
            "如确属不同病例请联系管理员。" % dup.final_name)

    try:
        plan = plan_names(session, case, archive_suffix)
    except naming.NamingError as exc:
        raise IngestError(str(exc))

    dest = _archive_dir(case, images=image_file) / plan["new_name"]
    adopt = False
    if dest.exists():
        if not _is_orphan_copy(session, dest, digest):
            raise IngestError("归档目标已存在：%s，请人工处理" % plan["new_name"])
        adopt = True

    # 1) 按计划回改已有分段（单段 → 多段时第一段要变成 _1）；2) 移入新文件。
    #    第 2 步最可能出错（跨挂载点复制），出错时把第 1 步原样改回，文件和库都保持不动。
    done: List[tuple] = []
    try:
        for r in plan["renames"]:
            v = session.get(Video, r["video_id"])
            old = Path(v.file_path)
            new = old.parent / r["to"]
            if old.exists():
                if new.exists():
                    raise IngestError("重命名目标已存在：%s，请人工处理" % r["to"])
                old.rename(new)
                done.append((old, new))
            v.file_path = str(new)
            v.final_name = r["to"]
            v.seq = naming.parse_filename(r["to"])["seq"]
        if adopt:
            src.unlink()        # 归档区里已经是一模一样的完整文件，只需删掉收件箱这份
        else:
            move_file(src, dest, sha256=digest)
    except (IngestError, OSError) as exc:
        for old, new in reversed(done):
            try:
                new.rename(old)
            except OSError:
                pass
        if isinstance(exc, IngestError):
            raise
        raise IngestError("归档失败，文件仍在收件箱，没有做任何改动。原因：%s" % os_reason(exc))

    # 3) 参数探测 + 缩略图
    meta = media.probe(dest)
    flags, playable = media.inspect_media(meta, dest.suffix)
    thumb_name = ("image-" if image_file else "video-") + digest + ".jpg"
    thumb = media.make_thumbnail(dest, settings.thumbs_dir / thumb_name)

    video = Video(
        case_id=case.id,
        seq=naming.parse_filename(plan["new_name"])["seq"],
        file_path=str(dest),
        final_name=plan["new_name"],
        original_name=src.name,
        size=dest.stat().st_size,
        sha256=digest,
        duration=meta.get("duration"),
        width=meta.get("width"),
        height=meta.get("height"),
        fps=meta.get("fps"),
        codec=meta.get("codec"),
        qc_flags=flags,
        playable=playable,
        thumbnail_path=str(thumb) if thumb else None,
        recorded_at=recorded_at,
        ingested_by=operator,
    )
    session.add(video)
    session.flush()

    # 归档后锁定拼音——文件名已经落盘，再改拼音会让名实不符
    if not case.pinyin_locked:
        case.pinyin_locked = True

    return {
        "video_id": video.id,
        "media_type": "image" if image_file else "video",
        "final_name": video.final_name,
        "path": video.file_path,
        "renamed": plan["renames"],
        "qc_flags": flags,
        "playable": playable,
        "sha256": digest,
    }


# --- 网页直传 ---------------------------------------------------------------
#
# 视频先写进 inbox/.uploading/<随机名>.part，传完整了才 os.replace 到 inbox 根下。
# os.replace 在同一文件系统内是原子操作，所以收件箱扫描永远看不到半个文件。

_BAD_CHARS = re.compile(r'[\/:*?"<>|\x00-\x1f]')


def safe_upload_name(filename: str) -> str:
    """清洗浏览器传来的文件名：只取最后一段、去掉非法字符、只收视频扩展名。"""
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    name = _BAD_CHARS.sub("_", name).strip(" .")
    name = name.lstrip(".@#")                 # 不允许伪装成隐藏或系统文件
    if not name:
        raise IngestError("文件名为空")
    suffix = Path(name).suffix.lower()
    if suffix not in settings.media_extensions:
        raise IngestError("不支持的文件类型「%s」，请上传视频或 JPG、PNG、WebP、BMP 图片"
                          % (suffix or "无扩展名"))
    stem = Path(name).stem[:180]              # 给 (2) 之类的后缀和扩展名留余量
    return stem + suffix


def upload_tmp_dir() -> Path:
    d = settings.inbox_dir / UPLOAD_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup_stale_parts(max_age_s: int = 24 * 3600) -> int:
    """清掉中断上传留下的半成品，避免越积越多。"""
    d = settings.inbox_dir / UPLOAD_DIR_NAME
    if not d.is_dir():
        return 0
    now = dt.datetime.now().timestamp()
    removed = 0
    for p in d.glob("*.part"):
        try:
            if now - p.stat().st_mtime > max_age_s:
                p.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def finalize_upload(part: Path, safe_name: str) -> Path:
    """半成品转正。同名则追加 (2)、(3)……绝不覆盖已有文件。"""
    root = settings.inbox_dir
    dest = root / safe_name
    if dest.exists():
        stem, suffix = Path(safe_name).stem, Path(safe_name).suffix
        for i in range(2, 1000):
            cand = root / ("%s(%d)%s" % (stem, i, suffix))
            if not cand.exists():
                dest = cand
                break
        else:
            raise IngestError("收件箱里同名文件过多，请先处理已有文件")
    os.replace(str(part), str(dest))
    return dest
