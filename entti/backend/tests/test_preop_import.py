"""加载术前录入表：用 openpyxl 现场造合成工作簿，不用任何真实数据。"""

import datetime as dt
import io

import pytest
from openpyxl import Workbook

from app.services import preop_import as pi

TODAY = dt.date.today()
D = TODAY.isoformat()

HEAD = ["手术日期", "院区", "手术间", "姓名", "住院号", "手术名称", "二线", "一线", "备注"]


def book(rows, header=HEAD, title_rows=0, sheet="术前录入表"):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for _ in range(title_rows):
        ws.append(["术前录入表（合成数据）"])
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def row(**kw):
    base = {"手术日期": D, "院区": "浦江", "手术间": "E03", "姓名": "张天宇", "住院号": "123456",
            "手术名称": "支撑喉镜下声带肿物切除术", "二线": "韩园", "一线": "葛志强", "备注": None}
    base.update(kw)
    return [base[h] for h in HEAD]


# --- 解析 ---------------------------------------------------------------------

def test_standard_table():
    out = pi.parse_workbook(book([row(), row(手术间="E05", 姓名="李四", 住院号="654321")]), "术前录入表.xlsx")
    assert [r["room"] for r in out["rows"]] == ["E03", "E05"]
    r = out["rows"][0]
    assert (r["name"], r["hospital_id"], r["surgery_name"]) == ("张天宇", "123456", "支撑喉镜下声带肿物切除术")
    assert (r["second_line"], r["first_line"], r["date"], r["site"]) == ("韩园", "葛志强", D, "浦江")
    assert out["dates_found"] == [D]


def test_title_rows_and_shuffled_columns_and_aliases():
    head = ["患者姓名", "术间", "手术名称", "病案号", "一线", "二线"]
    data = book([["王芳", "j1", "鼻内镜手术", "777", "葛志强", "韩园"]], header=head, title_rows=2)
    r = pi.parse_workbook(data, "x.xlsx")["rows"][0]
    assert (r["name"], r["room"], r["hospital_id"]) == ("王芳", "J01", "777")
    assert (r["second_line"], r["first_line"]) == ("韩园", "葛志强")
    assert r["date"] is None                       # 没有日期列，文件名也没有日期


@pytest.mark.parametrize("val", [
    dt.datetime(2026, 10, 9, 0, 0), dt.date(2026, 10, 9), "2026-10-09", "2026/10/9",
    "2026年10月9日", "20261009", 46304,
])
def test_date_spellings(val):
    assert pi.date_of(val) == dt.date(2026, 10, 9)


def test_date_junk_is_none():
    for v in (None, "", "明天", 12, 3.5, "2026-13-40"):
        assert pi.date_of(v) is None


def test_date_from_filename_when_no_date_column():
    head = ["手术间", "姓名", "手术名称", "二线", "一线"]
    data = book([["E03", "张天宇", "手术", "韩园", None]], header=head)
    out = pi.parse_workbook(data, "术前录入表_20261009_083000.xlsx")
    assert out["rows"][0]["date"] == "2026-10-09"


def test_lines_cleaning_and_warnings():
    out = pi.parse_workbook(book([
        row(二线="--", 一线="葛志强(带教)"),
        row(姓名="李四", 住院号="2", 二线="韩园、葛志强", 一线=""),
        row(姓名="王五", 住院号="3", 二线="查无此人", 一线="/"),
    ]), "x.xlsx")
    a, b, c = out["rows"]
    assert (a["second_line"], a["first_line"]) == ("", "葛志强") and a["notes"] == []
    assert b["second_line"] == "韩园" and any("多个人" in n for n in b["notes"])
    assert c["second_line"] == "查无此人" and any("不在人员名单" in n for n in c["notes"])
    assert c["first_line"] == ""


@pytest.mark.parametrize("hid, want", [("0012", "0012"), (123456.0, "123456"), (None, ""), ("  ", "  ")])
def test_hospital_id_values(hid, want):
    r = pi.parse_workbook(book([row(住院号=hid)]), "x.xlsx")["rows"][0]
    assert r["hospital_id"] == want and r["notes"] == []


def test_non_numeric_hospital_id_is_preserved():
    r = pi.parse_workbook(book([row(住院号="A12345")]), "x.xlsx")["rows"][0]
    assert r["hospital_id"] == "A12345" and not any("住院号" in n for n in r["notes"])


def test_remark_becomes_note():
    r = pi.parse_workbook(book([row(备注="跳台自E08")]), "x.xlsx")["rows"][0]
    assert any("跳台自E08" in n for n in r["notes"])


def test_blank_rows_skipped_and_nameless_row_warned():
    out = pi.parse_workbook(book([row(), [None] * 9, row(姓名=None, 手术间="E09")]), "x.xlsx")
    assert len(out["rows"]) == 1
    assert out["file_rows"] == 2
    assert any("没有姓名" in w and "E09" in w for w in out["warnings"])


def test_same_patient_same_room_merged():
    out = pi.parse_workbook(book([
        row(手术名称="手术甲", 二线=None), row(手术名称="手术乙", 二线="韩园"),
    ]), "x.xlsx")
    assert len(out["rows"]) == 1
    r = out["rows"][0]
    assert r["surgery_name"] == "手术甲；手术乙" and r["second_line"] == "韩园"


def test_same_name_other_room_stays_separate():
    out = pi.parse_workbook(book([row(), row(手术间="E05")]), "x.xlsx")
    assert len(out["rows"]) == 2


# --- 认不出的文件要说清原因 ----------------------------------------------------

def test_ole_xls_rejected():
    with pytest.raises(pi.PreopImportError, match="旧格式"):
        pi.parse_workbook(b"\xd0\xcf\x11\xe0" + b"\x00" * 100, "a.xls")


@pytest.mark.parametrize("data", [b"", b"hello"])
def test_not_excel(data):
    with pytest.raises(pi.PreopImportError):
        pi.parse_workbook(data, "a.xlsx")


def test_corrupt_zip():
    with pytest.raises(pi.PreopImportError, match="打不开"):
        pi.parse_workbook(b"PK\x03\x04garbage", "a.xlsx")


def test_his_raw_table_is_pointed_to_the_right_export():
    head = ["手术日期", "时间", "姓名", "住院号", "手术名称", "手术医师", "房间", "麻醉", "学科组"]
    with pytest.raises(pi.PreopImportError, match="HIS 的原始术前表"):
        pi.parse_workbook(book([], header=head), "x.xlsx")


def test_staff_table_is_pointed_to_the_right_export():
    head = ["序号", "麻醉医护", "术间", "外科医生*台数", "N"]
    with pytest.raises(pi.PreopImportError, match="人员排班表"):
        pi.parse_workbook(book([], header=head), "x.xlsx")


def test_surgery_plan_table_is_pointed_to_the_right_export():
    head = ["术间号", "全麻安排", "全麻台数", "术间预计总时长", "预计结束时间"]
    with pytest.raises(pi.PreopImportError, match="手术排班表"):
        pi.parse_workbook(book([], header=head), "x.xlsx")


def test_missing_columns_listed_with_headers_found():
    with pytest.raises(pi.PreopImportError) as e:
        pi.parse_workbook(book([], header=["手术间", "姓名", "二线", "一线"]), "x.xlsx")
    assert "缺少：手术名称" in str(e.value) and "手术间｜姓名｜二线｜一线" in str(e.value)


# --- 接口 ----------------------------------------------------------------------

def post_import(client, data, date=D, filename="术前录入表_x.xlsx"):
    return client.post("/api/schedule/import", params={"date": date, "filename": filename},
                       content=data, headers={"Content-Type": "application/octet-stream"})


def test_import_returns_draft_and_does_not_write(client):
    r = post_import(client, book([row(), row(手术间="E05", 姓名="李四", 住院号=None, 二线=None)]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stats"] == {"file_rows": 2, "imported": 2, "registered": 0, "other_date": 0, "no_staff": 0}
    assert [x["room"] for x in body["rows"]] == ["E03", "E05"]
    assert client.get("/api/schedule", params={"date": D}).json() == []   # 只是草稿，没入库


def test_import_other_date_rows_are_reported_not_imported(client):
    other = (TODAY + dt.timedelta(days=1)).isoformat()
    r = post_import(client, book([row(手术日期=other), row(手术日期=other, 姓名="李四", 手术间="E05")]))
    body = r.json()
    assert body["rows"] == [] and body["dates_found"] == [other]
    assert body["stats"]["other_date"] == 2


def test_import_without_dates_uses_page_date_with_warning(client):
    head = ["手术间", "姓名", "手术名称", "二线", "一线"]
    r = post_import(client, book([["E03", "张天宇", "手术", "韩园", None]], header=head), filename="a.xlsx")
    body = r.json()
    assert len(body["rows"]) == 1 and any("没有手术日期" in w for w in body["warnings"])


def test_import_marks_already_registered_and_counts_missing_staff(client):
    client.post("/api/schedule", json=[{"date": D, "room": "E03", "name": "张天宇",
                                         "hospital_id": "123456", "second_line": "韩园"}])
    r = post_import(client, book([row(), row(手术间="E05", 姓名="李四", 二线=None, 一线=None)]))
    body = r.json()
    assert body["stats"]["registered"] == 1 and body["stats"]["no_staff"] == 1
    assert [x["registered"] for x in body["rows"]] == [True, False]


def test_import_then_submit_then_reimport_fills_hospital_id_not_duplicate(client):
    first = post_import(client, book([row(住院号=None)])).json()["rows"]
    payload = [{"date": D, **{k: x[k] for k in ("room", "name", "hospital_id", "surgery_name",
                                                "second_line", "first_line")}} for x in first]
    assert client.post("/api/schedule", json=payload).json()["created"] == 1
    again = post_import(client, book([row(住院号="123456")])).json()["rows"]
    assert again[0]["registered"] is True         # 带上住院号也认得出是同一位
    payload = [{"date": D, **{k: x[k] for k in ("room", "name", "hospital_id", "surgery_name",
                                                "second_line", "first_line")}} for x in again]
    res = client.post("/api/schedule", json=payload).json()
    assert (res["created"], res["updated"], res["filled"]) == (0, 1, 1)
    assert len(client.get("/api/schedule", params={"date": D}).json()) == 1


def test_import_bad_file_is_400_with_reason(client):
    r = post_import(client, b"\xd0\xcf\x11\xe0" + b"\x00" * 50)
    assert r.status_code == 400 and "旧格式" in r.json()["detail"]


def test_import_writes_audit_without_patient_content(client):
    from app.db import SessionLocal
    from app.models import AuditLog

    post_import(client, book([row()]))
    with SessionLocal() as s:
        logs = [a for a in s.query(AuditLog).all() if a.action == "schedule.import_file"]
    assert len(logs) == 1 and logs[0].operator == "测试录入员"
    dump = str(logs[0].__dict__)
    for secret in ("张天宇", "123456", "韩园"):
        assert secret not in dump
