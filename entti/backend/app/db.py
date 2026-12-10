"""数据库连接与初始化。

SQLite 开 WAL（读写并发不打架），外键约束显式打开（SQLite 默认是关的，
不开的话 videos 的级联删除不会生效）。全文检索用 FTS5 虚表 + 触发器维护。
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, List, Optional

from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import settings
from .models import Base, Case, Dictionary, Schedule, split_anes

engine: Engine = create_engine(
    settings.db_url,
    future=True,
    connect_args={"check_same_thread": False, "timeout": 30},
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, future=True)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _record):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_session() -> Iterator[Session]:
    """FastAPI 依赖。"""
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


# --- 全文检索 ---------------------------------------------------------------

_FTS_SQL = [
    """CREATE VIRTUAL TABLE IF NOT EXISTS cases_fts USING fts5(
           name, name_pinyin, hospital_id, surgery_name, diagnosis, special_notes,
           content='', tokenize="unicode61"
       )""",
    """CREATE TRIGGER IF NOT EXISTS cases_fts_ai AFTER INSERT ON cases BEGIN
           INSERT INTO cases_fts(rowid, name, name_pinyin, hospital_id, surgery_name,
                                 diagnosis, special_notes)
           VALUES (new.id, new.name, new.name_pinyin, new.hospital_id,
                   COALESCE(new.surgery_name,''),
                   COALESCE(json_extract(new.form_json,'$.diagnosis'),''),
                   COALESCE(new.special_notes,''));
       END""",
    """CREATE TRIGGER IF NOT EXISTS cases_fts_ad AFTER DELETE ON cases BEGIN
           INSERT INTO cases_fts(cases_fts, rowid, name, name_pinyin, hospital_id,
                                 surgery_name, diagnosis, special_notes)
           VALUES ('delete', old.id, old.name, old.name_pinyin, old.hospital_id,
                   COALESCE(old.surgery_name,''),
                   COALESCE(json_extract(old.form_json,'$.diagnosis'),''),
                   COALESCE(old.special_notes,''));
       END""",
    """CREATE TRIGGER IF NOT EXISTS cases_fts_au AFTER UPDATE ON cases BEGIN
           INSERT INTO cases_fts(cases_fts, rowid, name, name_pinyin, hospital_id,
                                 surgery_name, diagnosis, special_notes)
           VALUES ('delete', old.id, old.name, old.name_pinyin, old.hospital_id,
                   COALESCE(old.surgery_name,''),
                   COALESCE(json_extract(old.form_json,'$.diagnosis'),''),
                   COALESCE(old.special_notes,''));
           INSERT INTO cases_fts(rowid, name, name_pinyin, hospital_id, surgery_name,
                                 diagnosis, special_notes)
           VALUES (new.id, new.name, new.name_pinyin, new.hospital_id,
                   COALESCE(new.surgery_name,''),
                   COALESCE(json_extract(new.form_json,'$.diagnosis'),''),
                   COALESCE(new.special_notes,''));
       END""",
]


# --- 字典种子 ---------------------------------------------------------------
# 插管工具来自表单 9.16；术式简写字典刻意留空，由录入时补充自动沉淀。

_SEED_DICTS = [
    ("tool", "tuoren_vl", "驼人可视喉镜", 10),
    ("tool", "ue_vl", "UE 可视喉镜", 20),
    ("tool", "ue_rigid", "UE 硬镜", 30),
    ("tool", "kehui_vl", "科惠可视喉镜", 40),
    ("tool", "disposcope", "帝视光棒", 50),
    ("tool", "nuojie", "诺捷光棒", 60),
    ("tool", "flexible", "软镜", 70),
    ("tool", "laryngeal_mask", "喉罩", 80),
    ("special", "bleeding", "出血", 10),
    ("special", "extreme_difficulty", "极困难", 20),
    ("special", "awake_intubation", "清醒插管", 30),
    ("special", "fogging", "镜头起雾", 40),
    ("special", "secretion", "分泌物", 50),
]


# --- 旧库升级 ---------------------------------------------------------------
#
# create_all 只会建缺的表，不会改已有表的结构。v0.1.2 起住院号允许为空（日间病人），
# 而 v0.1.0/0.1.1 建的库里这两列是 NOT NULL。SQLite 改不了列约束，只能重建表，
# 按官方文档的做法（sqlite.org/lang_altertable.html 第 7 节）：
#   关外键 → 事务内：建新表、拷数据、删旧表、新表改名、恢复索引和触发器 → 外键自检 → 提交
# 全程一个事务，任何一步出错整体回滚，旧库原样不动。动手前先整库备份一份。

log = logging.getLogger("entti")

_NOT_NULL_TO_DROP = (("cases", "hospital_id"), ("schedule", "hospital_id"))

# v0.1.7：「主麻」拆成二线、一线两列。加列用 ALTER TABLE ADD COLUMN 即可（可空列不用重建表），
# 加完从旧「主麻」值按「二线/一线」拆分回填
_COLUMNS_TO_ADD = (("cases", "second_line", "VARCHAR(64)"), ("cases", "first_line", "VARCHAR(64)"),
                   ("schedule", "second_line", "VARCHAR(64)"), ("schedule", "first_line", "VARCHAR(64)"),
                   ("schedule", "prefill", "JSON"))


def _columns(con: sqlite3.Connection, table: str) -> List[str]:
    return [r[1] for r in con.execute('PRAGMA table_info("%s")' % table)]


def _backfill_anes(con: sqlite3.Connection, table: str) -> int:
    rows = con.execute(
        'SELECT id, anesthesiologist FROM "%s" WHERE anesthesiologist IS NOT NULL '
        "AND anesthesiologist != '' AND second_line IS NULL AND first_line IS NULL" % table).fetchall()
    for rid, value in rows:
        second, first = split_anes(value)
        con.execute('UPDATE "%s" SET second_line=?, first_line=? WHERE id=?' % table,
                    (second, first, rid))
    return len(rows)


def _is_not_null(con: sqlite3.Connection, table: str, column: str) -> bool:
    for _cid, name, _type, notnull, _dflt, _pk in con.execute('PRAGMA table_info("%s")' % table):
        if name == column:
            return bool(notnull)
    return False


def _rebuild_without_not_null(con: sqlite3.Connection, table: str, column: str) -> None:
    old_sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                          (table,)).fetchone()[0]
    new_sql, n = re.subn(r"(\b%s\s+\w+(?:\(\d+\))?)\s+NOT\s+NULL" % re.escape(column),
                         r"\1", old_sql, count=1, flags=re.IGNORECASE)
    if n != 1:
        raise RuntimeError("认不出 %s.%s 的列定义，放弃升级：%s" % (table, column, old_sql))
    tmp = table + "__rebuild"
    new_sql, n = re.subn(r'^\s*CREATE\s+TABLE\s+("?)%s\1' % re.escape(table),
                         'CREATE TABLE "%s"' % tmp, new_sql, count=1, flags=re.IGNORECASE)
    if n != 1:
        raise RuntimeError("认不出 %s 的建表语句，放弃升级" % table)

    # 表上的索引和触发器会随旧表一起删掉，先记下来，改名后原样重建
    extras = [r[0] for r in con.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name=? AND type IN ('index','trigger') "
        "AND sql IS NOT NULL ORDER BY rowid", (table,))]
    cols = ", ".join('"%s"' % r[1] for r in con.execute('PRAGMA table_info("%s")' % table))

    con.execute('DROP TABLE IF EXISTS "%s"' % tmp)
    con.execute(new_sql)
    con.execute('INSERT INTO "%s" (%s) SELECT %s FROM "%s"' % (tmp, cols, cols, table))
    con.execute('DROP TABLE "%s"' % table)
    con.execute('ALTER TABLE "%s" RENAME TO "%s"' % (tmp, table))
    for sql in extras:
        con.execute(sql)


def upgrade_legacy_schema(db_path: Path, backup_dir: Optional[Path] = None) -> List[str]:
    """把旧版本建的库升级到当前结构，返回动过的表。新库或已升级过的库什么也不做。"""
    if not Path(db_path).exists():
        return []
    con = sqlite3.connect(str(db_path), isolation_level=None, timeout=30)
    try:
        todo = [(t, c) for t, c in _NOT_NULL_TO_DROP if _is_not_null(con, t, c)]
        existing = {t: _columns(con, t) for t in {t for t, _, _ in _COLUMNS_TO_ADD}}
        add = [(t, c, ty) for t, c, ty in _COLUMNS_TO_ADD
               if existing[t] and c not in existing[t]]       # 表还不存在的交给 create_all
        if not todo and not add:
            return []

        if backup_dir is not None:
            Path(backup_dir).mkdir(parents=True, exist_ok=True)
            dest = Path(backup_dir) / ("entti-before-upgrade-%s.db"
                                       % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
            bak = sqlite3.connect(str(dest))
            try:
                con.backup(bak)             # 在线备份，WAL 里还没回写的内容也包括在内
            finally:
                bak.close()
            log.warning("数据库结构需要升级，升级前的备份：%s", dest)

        # 必须在事务外关外键。开着的话 DROP TABLE cases 会先隐式 DELETE，
        # 按 ON DELETE CASCADE 把所有视频记录一起删光
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("BEGIN IMMEDIATE")
        try:
            for table, column in todo:
                _rebuild_without_not_null(con, table, column)
            filled = 0
            for table, column, coltype in add:
                con.execute('ALTER TABLE "%s" ADD COLUMN "%s" %s' % (table, column, coltype))
            for table in dict.fromkeys(t for t, _, _ in add):
                filled += _backfill_anes(con, table)
            broken = con.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                raise RuntimeError("升级后外键自检不通过：%r" % broken[:5])
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        if todo:
            log.warning("数据库结构已升级：%s 的住院号改为可空", "、".join(t for t, _ in todo))
        if add:
            log.warning("数据库结构已升级：%s 新增兼容字段，从原「主麻」拆分回填 %d 条",
                        "、".join(dict.fromkeys(t for t, _, _ in add)), filled)
        return list(dict.fromkeys([t for t, _ in todo] + [t for t, _, _ in add]))
    finally:
        con.close()


def init_db() -> None:
    upgrade_legacy_schema(settings.db_path, settings.backup_dir)
    Base.metadata.create_all(engine)
    # Retire legacy video QC marks without changing media or image validation.
    from .models import Video
    from sqlalchemy import update, func
    with engine.begin() as conn:
        conn.execute(update(Video).where(~Video.is_image, Video.qc_flags.isnot(None),
                     func.json_array_length(Video.qc_flags) > 0).values(qc_flags=[]))
    # Repair legacy returned rows that were appended to the end of the pool.
    from .models import ScheduleDraft
    from .services.schedule_pool import sort_pool
    with session_scope() as session:
        for draft in session.execute(select(ScheduleDraft)).scalars():
            ordered = sort_pool(session, draft.date, draft.rows)
            if ordered != draft.rows:
                draft.rows = ordered
                draft.revision += 1
    with engine.begin() as conn:
        for stmt in _FTS_SQL:
            conn.execute(text(stmt))
    with session_scope() as s:
        have = set(s.execute(select(Dictionary.type, Dictionary.key)).all())
        for typ, key, value, sort in _SEED_DICTS:
            if (typ, key) not in have:
                s.add(Dictionary(type=typ, key=key, value=value, sort=sort))
        # 回滚到旧版本期间录的登记只有「主麻」：再升上来时照样拆成二线/一线
        for model in (Case, Schedule):
            for r in s.execute(select(model).where(
                    model.second_line.is_(None), model.first_line.is_(None),
                    model.anesthesiologist.isnot(None), model.anesthesiologist != "")).scalars():
                r.second_line, r.first_line = split_anes(r.anesthesiologist)


# --- 脱敏编码 ---------------------------------------------------------------

def next_subject_code(session: Session, when: Optional[dt.date] = None) -> str:
    """ENTTI-{年}-{四位流水}，按年重新编号，生成后不可变。"""
    year = (when or dt.date.today()).year
    prefix = "ENTTI-%d-" % year
    row = session.execute(
        text("SELECT subject_code FROM cases WHERE subject_code LIKE :p "
             "ORDER BY subject_code DESC LIMIT 1"),
        {"p": prefix + "%"},
    ).first()
    nxt = int(row[0].rsplit("-", 1)[1]) + 1 if row else 1
    return "%s%04d" % (prefix, nxt)
