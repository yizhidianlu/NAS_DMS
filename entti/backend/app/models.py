"""数据模型。

一条 case = 一次插管。同一患者可有多条；一条 case 可挂多段 video
（只有镜下视频一种来源，多段仅因录像设备自动分段）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Optional

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey,
                        Integer, String, Text, UniqueConstraint, func, or_)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from .media_types import IMAGE_EXTENSIONS, is_image_name


class Base(DeclarativeBase):
    pass


class PortalLink(Base):
    """An opaque portal identity, bound to exactly one NAS registration."""
    __tablename__ = 'portal_links'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    schedule_id: Mapped[Optional[int]] = mapped_column(ForeignKey('schedule.id', ondelete='SET NULL'), unique=True)
    base_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[Any] = mapped_column(JSON)
    pending: Mapped[bool] = mapped_column(Boolean, default=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    imported_hash: Mapped[Optional[str]] = mapped_column(String(64))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class PortalIdentity(Base):
    """Private NAS identity, generated automatically on first file export."""
    __tablename__ = 'portal_identity'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    site: Mapped[str] = mapped_column(String(36), unique=True)
    secret: Mapped[str] = mapped_column(String(128))


def _now() -> dt.datetime:
    return dt.datetime.now()


# --- 病例 -------------------------------------------------------------------

# v0.1.6 起取消审核流程，数据是否齐全改由 services/completeness.py 随时判定。
# status 与 reviewed_* 列保留只为兼容旧库（不删列就不用迁移），程序不再读写它们；
# 新建病例一律写 draft。
STATUS_DRAFT = "draft"              # 待完成
STATUS_PENDING = "pending_review"   # 待审核
STATUS_ARCHIVED = "archived"        # 已归档
STATUS_RETURNED = "returned"        # 已退回
ALL_STATUS = (STATUS_DRAFT, STATUS_PENDING, STATUS_ARCHIVED, STATUS_RETURNED)

STATUS_LABELS = {
    STATUS_DRAFT: "待完成",
    STATUS_PENDING: "待审核",
    STATUS_ARCHIVED: "已归档",
    STATUS_RETURNED: "已退回",
}


class Case(Base):
    __tablename__ = "cases"

    id: Mapped[int] = mapped_column(primary_key=True)
    subject_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)

    # 身份（仅存于 NAS 内；对外导出一律用 subject_code）
    name: Mapped[str] = mapped_column(String(64), index=True)
    name_pinyin: Mapped[str] = mapped_column(String(128), index=True)
    pinyin_locked: Mapped[bool] = mapped_column(Boolean, default=False)
    # 日间病人术前登记时往往还没有住院号，允许先空着；视频入库前必须补齐（文件名要用）
    hospital_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)

    surgery_date: Mapped[dt.date] = mapped_column(Date, index=True)
    surgery_name: Mapped[Optional[str]] = mapped_column(String(128))
    surgery_abbr: Mapped[Optional[str]] = mapped_column(String(32))
    room: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    # 麻醉医生分二线、一线两列（v0.1.7 起）；anesthesiologist 保留为「二线/一线」合并显示，
    # 兼容旧数据与旧界面，由 join_anes() 随两列一起维护，不单独写
    second_line: Mapped[Optional[str]] = mapped_column(String(64))
    first_line: Mapped[Optional[str]] = mapped_column(String(64))
    anesthesiologist: Mapped[Optional[str]] = mapped_column(String(64), index=True)

    tool: Mapped[Optional[str]] = mapped_column(String(32), index=True)
    attempts: Mapped[Optional[int]] = mapped_column(Integer)
    subjective_grade: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    ids_score: Mapped[Optional[int]] = mapped_column(Integer)
    suggested_grade: Mapped[Optional[str]] = mapped_column(String(4), index=True)

    special_notes: Mapped[Optional[Any]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default=STATUS_DRAFT, index=True)

    form_version: Mapped[Optional[str]] = mapped_column(String(16))
    form_json: Mapped[Optional[Any]] = mapped_column(JSON, default=dict)
    scores_json: Mapped[Optional[Any]] = mapped_column(JSON, default=dict)
    severity_json: Mapped[Optional[Any]] = mapped_column(JSON, default=dict)

    created_by: Mapped[Optional[str]] = mapped_column(String(64))
    updated_by: Mapped[Optional[str]] = mapped_column(String(64))
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(64))
    review_comment: Mapped[Optional[str]] = mapped_column(Text)
    reviewed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)

    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    videos: Mapped[list["Video"]] = relationship(
        back_populates="case", cascade="all, delete-orphan",
        order_by="Video.seq, Video.id")

    __table_args__ = (
        # 同一患者同一天可有多次插管，所以这里不设唯一约束——由人工在界面上确认
        {},
    )

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)


def join_anes(second_line: Optional[str], first_line: Optional[str]) -> Optional[str]:
    """二线、一线合成旧「主麻」列的显示值：「韩园/葛志强」。只有一个时就是那个人。"""
    parts = [p.strip() for p in (second_line, first_line) if p and p.strip()]
    return "/".join(parts) or None


def split_anes(value: Optional[str]) -> tuple:
    """旧「主麻」值拆成 (二线, 一线)。科室原来的写法是「二线/一线」。"""
    v = (value or "").replace("／", "/").strip()
    if not v:
        return None, None
    if "/" in v:
        a, b = [x.strip() or None for x in v.split("/", 1)]
        return a, b
    return None, v          # 只写了一个名字的，按一线处理


# --- 视频 -------------------------------------------------------------------

class Video(Base):
    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), index=True)
    seq: Mapped[Optional[int]] = mapped_column(Integer)   # None = 单段，不带后缀

    file_path: Mapped[str] = mapped_column(String(512))
    final_name: Mapped[str] = mapped_column(String(256), index=True)
    original_name: Mapped[str] = mapped_column(String(256))
    size: Mapped[Optional[int]] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)

    duration: Mapped[Optional[float]] = mapped_column(Float)
    width: Mapped[Optional[int]] = mapped_column(Integer)
    height: Mapped[Optional[int]] = mapped_column(Integer)
    fps: Mapped[Optional[float]] = mapped_column(Float)
    codec: Mapped[Optional[str]] = mapped_column(String(32))

    qc_flags: Mapped[Optional[Any]] = mapped_column(JSON, default=list)
    playable: Mapped[bool] = mapped_column(Boolean, default=True)
    thumbnail_path: Mapped[Optional[str]] = mapped_column(String(512))
    preview_path: Mapped[Optional[str]] = mapped_column(String(512))

    recorded_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)
    ingested_by: Mapped[Optional[str]] = mapped_column(String(64))
    ingested_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    case: Mapped["Case"] = relationship(back_populates="videos")

    @hybrid_property
    def is_image(self) -> bool:
        return is_image_name(self.final_name)

    @is_image.expression
    def is_image(cls):
        return or_(*(func.lower(cls.final_name).like('%' + ext)
                     for ext in sorted(IMAGE_EXTENSIONS)))

    @property
    def qc_ok(self) -> bool:
        return not self.is_image or not (self.qc_flags or [])


# --- 术前登记 ---------------------------------------------------------------

class Schedule(Base):
    __tablename__ = "schedule"

    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    room: Mapped[Optional[str]] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(64), index=True)
    hospital_id: Mapped[Optional[str]] = mapped_column(String(32), index=True)   # 日间病人可空
    surgery_name: Mapped[Optional[str]] = mapped_column(String(128))
    second_line: Mapped[Optional[str]] = mapped_column(String(64))     # 二线
    first_line: Mapped[Optional[str]] = mapped_column(String(64))      # 一线
    anesthesiologist: Mapped[Optional[str]] = mapped_column(String(64))   # 「二线/一线」合并显示
    case_id: Mapped[Optional[int]] = mapped_column(ForeignKey("cases.id"), index=True)
    created_by: Mapped[Optional[str]] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    prefill: Mapped[Optional[Any]] = mapped_column(JSON)

    # 住院号为空的行不受这条约束（SQLite 里 NULL 互不相等），它们的去重在导入时按姓名做
    __table_args__ = (UniqueConstraint("date", "hospital_id", "room",
                                       name="uq_schedule_day_patient_room"),)


class SchedulePoolOrder(Base):
    """Date-scoped source order survives removal from the pending pool."""
    __tablename__ = "schedule_pool_order"
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    rows: Mapped[Any] = mapped_column(JSON)


class ScheduleDraft(Base):
    """Pending registration rows shared by surgery date; not registered cases."""
    __tablename__ = "schedule_drafts"

    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    rows: Mapped[Any] = mapped_column(JSON)
    updated_by: Mapped[Optional[str]] = mapped_column(String(64))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


# --- 字典 -------------------------------------------------------------------

class Dictionary(Base):
    __tablename__ = "dictionaries"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(32), index=True)   # tool/surgery_abbr/special/room/person
    key: Mapped[str] = mapped_column(String(64))
    value: Mapped[str] = mapped_column(String(128))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    __table_args__ = (UniqueConstraint("type", "key", name="uq_dict_type_key"),)


# --- 审计 -------------------------------------------------------------------

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    operator: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    client_ip: Mapped[Optional[str]] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48), index=True)
    target_type: Mapped[Optional[str]] = mapped_column(String(32))
    target_id: Mapped[Optional[str]] = mapped_column(String(64))
    detail: Mapped[Optional[Any]] = mapped_column(JSON)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, index=True)


# --- 用户（一期建表不启用，二期开登录时直接用） -----------------------------

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[Optional[str]] = mapped_column(String(128))
    display_name: Mapped[Optional[str]] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16), default="entry")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
