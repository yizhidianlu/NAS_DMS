"""旧库升级：v0.1.0/0.1.1 建的库里住院号是 NOT NULL，v0.1.2 起要允许为空。

用 v0.1.0 镜像实际建出来的表结构（fixtures/schema_v0_1_0.sql）造一个带数据的旧库，
升级后逐项核对：约束放开了、数据一条没少、外键和级联还在、索引、触发器、全文检索都照常。
这些测试不碰 app 的数据库，每个用例自己在临时目录里建库。
"""

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app import db as appdb
from app.models import Base

FIXTURE = Path(__file__).parent / "fixtures" / "schema_v0_1_0.sql"
T0 = "2026-09-18 10:00:00"


def _legacy_db(path: Path) -> None:
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")          # NAS 上的库是 WAL 模式
    con.executescript(FIXTURE.read_text(encoding="utf-8"))
    con.execute("PRAGMA foreign_keys=ON")
    con.execute(
        "INSERT INTO cases (id, subject_code, name, name_pinyin, pinyin_locked, hospital_id,"
        " surgery_date, status, form_json, special_notes, created_at, updated_at)"
        " VALUES (1, 'ENTTI-2026-0001', '张天宇', 'zhangtianyu', 1, '123456', '2026-09-18',"
        " 'archived', '{\"diagnosis\": \"声带息肉\"}', '[]', ?, ?)", (T0, T0))
    con.execute(
        "INSERT INTO videos (id, case_id, file_path, final_name, original_name, sha256,"
        " playable, ingested_at) VALUES (1, 1, '/videos/2026/09/20260918zhangtianyu123456.mp4',"
        " '20260918zhangtianyu123456.mp4', 'rec.mp4', 'ab12', 1, ?)", (T0,))
    con.execute(
        "INSERT INTO schedule (id, date, room, name, hospital_id, case_id, created_at)"
        " VALUES (1, '2026-09-18', '3', '张天宇', '123456', 1, ?)", (T0,))
    con.execute(
        "INSERT INTO audit_logs (operator, action, ts) VALUES ('鲁杰', 'case.create', ?)", (T0,))
    con.commit()
    con.close()


def _notnull(con, table, column) -> bool:
    return any(r[1] == column and r[3] for r in con.execute("PRAGMA table_info(%s)" % table))


def _objects(con, kind):
    return sorted(r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type=? AND sql IS NOT NULL", (kind,)))


def _fts(con, term):
    return [r[0] for r in con.execute(
        "SELECT rowid FROM cases_fts WHERE cases_fts MATCH ?", (term,))]


@pytest.fixture
def legacy(tmp_path):
    path = tmp_path / "entti.db"
    _legacy_db(path)
    return path


def test_upgrade_relaxes_hospital_id_and_keeps_everything_else(legacy, tmp_path):
    con = sqlite3.connect(str(legacy))
    indexes, triggers = _objects(con, "index"), _objects(con, "trigger")
    con.close()

    assert appdb.upgrade_legacy_schema(legacy, tmp_path / "backup") == ["cases", "schedule"]

    con = sqlite3.connect(str(legacy))
    con.execute("PRAGMA foreign_keys=ON")
    assert not _notnull(con, "cases", "hospital_id")
    assert not _notnull(con, "schedule", "hospital_id")
    assert _notnull(con, "cases", "name") and _notnull(con, "schedule", "date"), \
        "别的 NOT NULL 约束不能被连带去掉"

    # 数据一条不少，关联不断
    assert con.execute("SELECT name, hospital_id, status FROM cases").fetchall() == \
        [("张天宇", "123456", "archived")]
    assert con.execute("SELECT case_id FROM videos").fetchall() == [(1,)]
    assert con.execute("SELECT case_id, hospital_id FROM schedule").fetchall() == [(1, "123456")]
    assert con.execute("SELECT count(*) FROM audit_logs").fetchone() == (1,)

    # 结构完好
    assert _objects(con, "index") == indexes
    assert _objects(con, "trigger") == triggers
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert not [n for n in _objects(con, "table") if n.endswith("__rebuild")]

    # 全文检索：旧数据搜得到；新插入的无住院号病例由触发器照常维护
    assert _fts(con, "zhangtianyu*") == [1]
    con.execute(
        "INSERT INTO cases (id, subject_code, name, name_pinyin, pinyin_locked, hospital_id,"
        " surgery_date, status, created_at, updated_at)"
        " VALUES (2, 'ENTTI-2026-0002', '李日间', 'lirijian', 0, NULL, '2026-09-28', 'draft', ?, ?)",
        (T0, T0))
    assert _fts(con, "lirijian*") == [2]
    con.execute("UPDATE cases SET hospital_id='778899' WHERE id=2")
    assert _fts(con, "778899*") == [2]

    # 住院号非空时，登记表的唯一约束照旧生效
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO schedule (date, room, name, hospital_id, created_at)"
                    " VALUES ('2026-09-18', '3', '张天宇', '123456', ?)", (T0,))

    # 级联删除还在：删病例，视频记录跟着删
    con.execute("DELETE FROM schedule")
    con.execute("DELETE FROM cases WHERE id=1")
    assert con.execute("SELECT count(*) FROM videos").fetchone() == (0,)
    con.close()


def test_upgrade_takes_a_backup_first(legacy, tmp_path):
    appdb.upgrade_legacy_schema(legacy, tmp_path / "backup")
    backups = list((tmp_path / "backup").glob("entti-before-upgrade-*.db"))
    assert len(backups) == 1
    con = sqlite3.connect(str(backups[0]))
    assert _notnull(con, "cases", "hospital_id"), "备份必须是升级前的原样"
    assert con.execute("SELECT count(*) FROM videos").fetchone() == (1,)
    con.close()


def test_upgrade_runs_only_once(legacy, tmp_path):
    appdb.upgrade_legacy_schema(legacy, tmp_path / "backup")
    assert appdb.upgrade_legacy_schema(legacy, tmp_path / "backup") == []
    assert len(list((tmp_path / "backup").glob("*.db"))) == 1, "第二次不该再备份"


def test_failed_upgrade_leaves_the_old_database_untouched(legacy, monkeypatch):
    real = appdb._rebuild_without_not_null

    def flaky(con, table, column):
        if table == "schedule":                     # cases 已经重建完，再让第二张表失败
            raise RuntimeError("模拟升级中途出错")
        real(con, table, column)

    monkeypatch.setattr(appdb, "_rebuild_without_not_null", flaky)
    with pytest.raises(RuntimeError):
        appdb.upgrade_legacy_schema(legacy)

    con = sqlite3.connect(str(legacy))
    assert _notnull(con, "cases", "hospital_id"), "cases 的改动必须随整个事务一起回滚"
    assert con.execute("SELECT count(*) FROM cases").fetchone() == (1,)
    assert con.execute("SELECT count(*) FROM videos").fetchone() == (1,)
    assert not [n for n in _objects(con, "table") if n.endswith("__rebuild")]
    assert _fts(con, "zhangtianyu*") == [1]
    con.close()


def test_current_schema_needs_no_upgrade(tmp_path):
    path = tmp_path / "fresh.db"
    Base.metadata.create_all(create_engine("sqlite:///%s" % path))
    assert appdb.upgrade_legacy_schema(path, tmp_path / "backup") == []
    assert not (tmp_path / "backup").exists()


def test_missing_database_is_left_to_create_all(tmp_path):
    assert appdb.upgrade_legacy_schema(tmp_path / "nope.db") == []
    assert not (tmp_path / "nope.db").exists()


# --- v0.1.7：「主麻」拆成二线、一线 -------------------------------------------

def _anes(con, table):
    return con.execute('SELECT anesthesiologist, second_line, first_line FROM "%s" ORDER BY id'
                       % table).fetchall()


def test_v010_database_gets_both_lines_backfilled(legacy, tmp_path):
    con = sqlite3.connect(str(legacy))
    con.execute("UPDATE cases SET anesthesiologist='韩园/葛志强'")
    con.execute("UPDATE schedule SET anesthesiologist='韩园/葛志强'")
    con.execute("INSERT INTO schedule (date, room, name, hospital_id, anesthesiologist, created_at)"
                " VALUES ('2026-09-18', '5', '李四', '222', '盛新芳', ?)", (T0,))
    con.commit()
    con.close()

    assert appdb.upgrade_legacy_schema(legacy, tmp_path / "backup") == ["cases", "schedule"]
    con = sqlite3.connect(str(legacy))
    assert _anes(con, "cases") == [("韩园/葛志强", "韩园", "葛志强")]
    assert _anes(con, "schedule") == [("韩园/葛志强", "韩园", "葛志强"), ("盛新芳", None, "盛新芳")], \
        "斜杠前二线、后一线；只写一个名字的按一线"
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con.close()


def test_v016_database_only_gets_the_new_columns(tmp_path):
    """v0.1.2–0.1.6 的库：住院号已经可空，只差二线/一线两列。"""
    path = tmp_path / "v016.db"
    Base.metadata.create_all(create_engine("sqlite:///%s" % path))
    con = sqlite3.connect(str(path))
    for t in ("cases", "schedule"):
        con.execute('ALTER TABLE "%s" DROP COLUMN second_line' % t)
        con.execute('ALTER TABLE "%s" DROP COLUMN first_line' % t)
    con.execute("INSERT INTO schedule (date, room, name, anesthesiologist, created_at)"
                " VALUES ('2026-09-28', 'E03', '王洋', '徐静/盛新芳', ?)", (T0,))
    con.commit()
    con.close()

    assert appdb.upgrade_legacy_schema(path, tmp_path / "backup") == ["cases", "schedule"]
    con = sqlite3.connect(str(path))
    assert _anes(con, "schedule") == [("徐静/盛新芳", "徐静", "盛新芳")]
    con.close()
    assert appdb.upgrade_legacy_schema(path, tmp_path / "backup") == [], "第二次什么都不做"
    assert len(list((tmp_path / "backup").glob("*.db"))) == 1
