"""端到端接口测试：走完录入员真实会走的那条路。

登记 → 建病例 → 填表 → 拷视频进收件箱 → 绑定入库 → 提交 → 审核 → 统计。
"""

import datetime as dt

import pytest

TODAY = dt.date.today().isoformat()


def healthy_form(**kw):
    a = {
        "name": "张天宇", "name_pinyin": "zhangtianyu", "age": 40, "sex": "female",
        "height_cm": 165, "weight_kg": 55, "hospital_id": "123456",
        "surgery_date": TODAY, "asa": "I", "prior_difficult_intubation": False,
        "thyromental": ">6.5", "mallampati": "I",
        "has_special_history": False, "special_history": [],
        "has_external_indicators": False, "external_indicators": [],
        "has_airway_disease": False, "airway_disease": [],
        "has_trauma": False, "trauma": [],
        "has_radiotherapy": False, "radiotherapy": [],
        "has_clinical_signs": False, "clinical_signs": [],
        "has_laryngoscopy": False, "laryngoscopy": [],
        "has_physiology": False, "physiology": [],
        "tve_viewing_restriction": "none",
        "tool": "ue_vl", "subjective_grade": 1,
        "attempts": 1, "ids_n1": 0, "ids_n2": 0, "ids_n3": 0,
        "ids_n4": 0, "ids_n5": 0, "ids_n6": 0, "ids_n7": 0,
    }
    a.update(kw)
    return a


def make_case(client, name="张天宇", hospital_id="123456", date=TODAY):
    r = client.post("/api/cases", json={
        "name": name, "hospital_id": hospital_id, "surgery_date": date,
        "surgery_name": "支撑喉镜下声带肿物切除术", "room": "3",
        "anesthesiologist": "韩园"})
    assert r.status_code == 201, r.text
    return r.json()


# --- 基础 -------------------------------------------------------------------

def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["form_version"] == "9.16-r11"
    from app import __version__
    assert body["version"] == __version__
    assert body["media_tools"]["ffprobe"] is True


def test_form_schema_served(client):
    r = client.get("/api/form/schema")
    assert r.status_code == 200
    assert any(s["id"] == "airway_measurements" for s in r.json()["sections"])


def test_live_compute(client):
    r = client.post("/api/form/compute", json=healthy_form())
    assert r.status_code == 200
    body = r.json()
    assert body["errors"] == []
    assert body["scores"]["suggested_grade"]["grade"] == "1A"


def test_pinyin_endpoint_handles_polyphonic_surname(client):
    assert client.post("/api/pinyin", json={"name": "单田芳"}).json()["pinyin"] == "shantianfang"
    bad = client.post("/api/pinyin", json={"name": "   "}).json()
    assert bad["ok"] is False


def test_seed_dictionary_has_all_eight_tools(client):
    tools = client.get("/api/dicts", params={"type": "tool"}).json()["tool"]
    assert len(tools) == 8
    assert {t["key"] for t in tools} >= {"ue_vl", "flexible", "disposcope"}


# --- 术前登记 ---------------------------------------------------------------

def test_schedule_import_is_idempotent(client):
    rows = [{"date": TODAY, "room": "3", "name": "张天宇", "hospital_id": "123456",
             "surgery_name": "显微支撑喉镜手术", "anesthesiologist": "韩园"}]
    first = client.post("/api/schedule", json=rows).json()
    assert first["created"] == 1
    second = client.post("/api/schedule", json=rows).json()
    assert (second["created"], second["updated"]) == (0, 1), "重复粘贴不应产生重复行"


def test_schedule_rejects_unconvertible_name(client):
    r = client.post("/api/schedule", json=[
        {"date": TODAY, "room": "1", "name": "123", "hospital_id": "999", "first_line": "葛志强"}]).json()
    assert r["created"] == 0 and len(r["errors"]) == 1


def test_duplicate_lines_in_one_paste_do_not_duplicate(client):
    row = {"date": TODAY, "room": "3", "name": "张天宇", "hospital_id": "123456", "first_line": "葛志强"}
    r = client.post("/api/schedule", json=[row, dict(row)])
    assert r.status_code == 201, r.text
    assert (r.json()["created"], r.json()["updated"]) == (1, 1)
    exported=client.post('/api/portal/export',params={'date':TODAY})
    assert exported.status_code==200,exported.text
    assert len(exported.json()['payload']['rows'])==1


# --- 日间病人：登记时还没有住院号 -------------------------------------------

def test_schedule_accepts_rows_without_hospital_id(client):
    r = client.post("/api/schedule", json=[
        {"date": TODAY, "room": "3", "name": "李日间", "first_line": "葛志强"},
        {"date": TODAY, "room": "3", "name": "王日间", "hospital_id": "", "first_line": "葛志强"},
        {"date": TODAY, "room": "3", "name": "张天宇", "hospital_id": "123456", "first_line": "葛志强"},
    ])
    assert r.status_code == 201, r.text
    assert r.json()["created"] == 3
    rows = {x["name"]: x for x in client.get("/api/schedule", params={"date": TODAY}).json()}
    assert rows["李日间"]["hospital_id"] is None and rows["王日间"]["hospital_id"] is None
    assert rows["张天宇"]["hospital_id"] == "123456"


def test_schedule_accepts_non_numeric_hospital_id(client):
    r = client.post("/api/schedule", json=[
        {"date": TODAY, "room": "3", "name": "张三", "hospital_id": "A12", "first_line": "葛志强"}])
    assert r.status_code == 201
    assert client.get('/api/schedule',params={'date':TODAY}).json()[0]['hospital_id'] == 'A12'


def test_rows_without_hospital_id_are_matched_by_name(client):
    """没有住院号就按姓名认人——重复粘贴仍然是更新，不会多出一条。"""
    row = [{"date": TODAY, "room": "3", "name": "李日间", "surgery_name": "扁桃体切除术", "first_line": "葛志强"}]
    assert client.post("/api/schedule", json=row).json()["created"] == 1
    again = client.post("/api/schedule", json=row).json()
    assert (again["created"], again["updated"]) == (0, 1)
    assert len(client.get("/api/schedule", params={"date": TODAY}).json()) == 1


def test_repaste_with_hospital_id_fills_the_gap_instead_of_duplicating(client):
    client.post("/api/schedule", json=[{"date": TODAY, "room": "3", "name": "李日间", "first_line": "葛志强"}])
    r = client.post("/api/schedule", json=[
        {"date": TODAY, "room": "3", "name": "李日间", "hospital_id": "778899", "first_line": "葛志强"}]).json()
    assert (r["created"], r["updated"], r["filled"]) == (0, 1, 1)
    rows = client.get("/api/schedule", params={"date": TODAY}).json()
    assert [x["hospital_id"] for x in rows] == ["778899"]


def test_repaste_also_fills_the_case_already_created(client):
    """已经建档的日间病人，手术当天带着住院号重贴一次清单，病例上的住院号也补上。"""
    client.post("/api/schedule", json=[{"date": TODAY, "room": "3", "name": "李日间", "first_line": "葛志强"}])
    sch = client.get("/api/schedule", params={"date": TODAY}).json()[0]
    case = client.post("/api/cases", json={
        "name": "李日间", "hospital_id": sch["hospital_id"], "surgery_date": TODAY,
        "room": "3", "schedule_id": sch["id"]}).json()
    assert case["hospital_id"] is None

    client.post("/api/schedule", json=[
        {"date": TODAY, "room": "3", "name": "李日间", "hospital_id": "778899", "first_line": "葛志强"}])
    assert client.get("/api/cases/%d" % case["id"]).json()["hospital_id"] == "778899"


def test_schedule_list_shows_hospital_id_filled_on_the_case(client):
    """登记时空着、建档后在病例表单里补上的，登记列表里也要看得到。"""
    client.post("/api/schedule", json=[{"date": TODAY, "room": "3", "name": "张天宇", "first_line": "葛志强"}])
    sch = client.get("/api/schedule", params={"date": TODAY}).json()[0]
    case = client.post("/api/cases", json={
        "name": "张天宇", "surgery_date": TODAY, "schedule_id": sch["id"]}).json()
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    assert client.get("/api/schedule", params={"date": TODAY}).json()[0]["hospital_id"] == "123456"


def test_case_without_hospital_id_is_filled_in_through_the_form(client):
    r = client.post("/api/cases", json={"name": "张天宇", "surgery_date": TODAY})
    assert r.status_code == 201, r.text
    case = r.json()
    assert case["hospital_id"] is None

    body = client.put("/api/cases/%d" % case["id"], json=healthy_form(hospital_id=None)).json()
    assert any(e["field"] == "hospital_id" for e in body["errors"]), "表单里仍然是必填项"
    assert body["hospital_id"] is None

    body = client.put("/api/cases/%d" % case["id"], json=healthy_form()).json()
    assert body["errors"] == [] and body["hospital_id"] == "123456"


def test_text_hospital_id_in_form_reaches_the_record(client):
    case = client.post("/api/cases", json={"name": "张天宇", "surgery_date": TODAY}).json()
    body = client.put("/api/cases/%d" % case["id"], json=healthy_form(hospital_id="12a")).json()
    assert not any(e["field"] == "hospital_id" for e in body["errors"])
    assert body["hospital_id"] == "12a"


def test_search_works_before_and_after_hospital_id_is_filled(client):
    case = client.post("/api/cases", json={"name": "张天宇", "surgery_date": TODAY}).json()
    assert client.get("/api/cases", params={"q": "zhangtianyu"}).json()["total"] == 1
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    assert client.get("/api/cases", params={"q": "123456"}).json()["total"] == 1
    assert client.get("/api/cases", params={"q": "zhangtianyu"}).json()["total"] == 1


# --- 病例 -------------------------------------------------------------------

def test_create_case_assigns_pinyin_and_subject_code(client):
    case = make_case(client)
    assert case["name_pinyin"] == "zhangtianyu"
    assert case["subject_code"].startswith("ENTTI-%d-" % dt.date.today().year)
    assert case["complete"] is False, "刚建档：没视频、表单没填"


def test_subject_codes_increment(client):
    a = make_case(client, hospital_id="111111")
    b = make_case(client, hospital_id="222222")
    assert int(b["subject_code"][-4:]) == int(a["subject_code"][-4:]) + 1


def test_case_accepts_non_numeric_hospital_id(client):
    r = client.post("/api/cases", json={"name": "张三", "hospital_id": "A12",
                                        "surgery_date": TODAY})
    assert r.status_code == 201 and r.json()['hospital_id'] == 'A12'


def test_save_form_recomputes_scores_server_side(client):
    case = make_case(client)
    r = client.put("/api/cases/%d" % case["id"], json=healthy_form())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["errors"] == []
    assert body["scores"]["wilson"]["score"] == 0
    assert body["suggested_grade"] == "1A"
    assert body["tool"] == "ue_vl"


def test_save_form_keeps_draft_and_reports_errors(client):
    case = make_case(client)
    bad = healthy_form(mallampati=None)
    body = client.put("/api/cases/%d" % case["id"], json=bad).json()
    assert any(e["field"] == "mallampati" for e in body["errors"])
    assert body["complete"] is False, "有错也要能保存，只是算作有缺项"


def test_search_by_pinyin_and_hospital_id(client):
    make_case(client)
    assert client.get("/api/cases", params={"q": "zhangtianyu"}).json()["total"] == 1
    assert client.get("/api/cases", params={"q": "123456"}).json()["total"] == 1
    assert client.get("/api/cases", params={"q": "buzai"}).json()["total"] == 0


def test_filter_by_missing_video(client):
    make_case(client)
    assert client.get("/api/cases", params={"has_video": False}).json()["total"] == 1
    assert client.get("/api/cases", params={"has_video": True}).json()["total"] == 0


# --- 入库 -------------------------------------------------------------------

def test_inbox_lists_and_qc_passes_for_compliant_video(client, make_video):
    rel = make_video("recording01.mp4")
    body = client.get("/api/inbox").json()
    assert body["count"] == 1
    item = body["items"][0]
    assert item["rel_path"] == rel
    assert item["meta"]["height"] == 720
    assert round(item["meta"]["fps"]) == 30
    assert item["qc_flags"] == [], item["qc_flags"]
    assert item["playable"] is True


def test_video_parameters_do_not_trigger_compliance_flags(client, make_video):
    make_video("lowres.mp4", size="640x480", rate=25)
    item = client.get("/api/inbox").json()["items"][0]
    assert item["qc_flags"] == []
    assert item["meta"]["height"] == 480 and item["meta"]["fps"] == 25


def test_preview_then_ingest_produces_the_agreed_filename(client, make_video):
    case = make_case(client)
    rel = make_video("anything.mp4")

    pv = client.post("/api/inbox/preview",
                     json={"rel_path": rel, "case_id": case["id"]}).json()
    expected = "%s%s%s.mp4" % (TODAY.replace("-", ""), "zhangtianyu", "123456")
    assert pv["new_name"] == expected
    assert pv["renames"] == []
    assert pv["duplicate_of"] is None

    r = client.post("/api/inbox/ingest",
                    json={"rel_path": rel, "case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["final_name"] == expected
    assert client.get("/api/inbox").json()["count"] == 0, "入库后应从收件箱移走"

    full = client.get("/api/cases/%d" % case["id"]).json()
    assert len(full["videos"]) == 1
    assert full["videos"][0]["sha256"]


def test_second_segment_renames_the_first(client, make_video):
    """一例从单段变多段：第一段必须回改为 _1，不能留不带后缀的孤儿文件。"""
    case = make_case(client)
    stem = "%s%s%s" % (TODAY.replace("-", ""), "zhangtianyu", "123456")

    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("a.mp4"), "case_id": case["id"]})
    rel2 = make_video("b.mp4", seconds=7)

    pv = client.post("/api/inbox/preview",
                     json={"rel_path": rel2, "case_id": case["id"]}).json()
    assert pv["new_name"] == stem + "_2.mp4"
    assert pv["renames"] == [{"video_id": pv["renames"][0]["video_id"],
                              "from": stem + ".mp4", "to": stem + "_1.mp4"}]

    client.post("/api/inbox/ingest", json={"rel_path": rel2, "case_id": case["id"]})
    names = sorted(v["final_name"] for v in
                   client.get("/api/cases/%d" % case["id"]).json()["videos"])
    assert names == [stem + "_1.mp4", stem + "_2.mp4"]


def test_identical_file_is_rejected_as_duplicate(client, make_video):
    case = make_case(client)
    rel = make_video("x.mp4")
    client.post("/api/inbox/ingest", json={"rel_path": rel, "case_id": case["id"]})

    import shutil
    from app.config import settings
    archived = sorted(settings.videos_dir.rglob("*.mp4"))
    assert len(archived) == 1, archived
    shutil.copy(str(archived[0]), str(settings.inbox_dir / "copy.mp4"))

    r = client.post("/api/inbox/ingest",
                    json={"rel_path": "copy.mp4", "case_id": case["id"]})
    assert r.status_code == 400
    assert "SHA-256" in r.json()["detail"]


def test_ingest_locks_the_pinyin(client, make_video):
    case = make_case(client)
    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    assert client.get("/api/cases/%d" % case["id"]).json()["pinyin_locked"] is True

    r = client.put("/api/cases/%d" % case["id"],
                   json=healthy_form(name_pinyin="zhangtianyuu"))
    assert r.status_code == 409, "归档后改拼音会让文件名与记录对不上"


def test_ingest_waits_for_hospital_id(client, make_video):
    case = client.post("/api/cases", json={"name": "张天宇", "surgery_date": TODAY}).json()
    rel = make_video("day.mp4")
    for path in ("/api/inbox/preview", "/api/inbox/ingest"):
        r = client.post(path, json={"rel_path": rel, "case_id": case["id"]})
        assert r.status_code == 400
        assert "还没有住院号" in r.json()["detail"]
    assert client.get("/api/inbox").json()["count"] == 1, "被拦下的文件必须原样留在收件箱"

    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    r = client.post("/api/inbox/ingest", json={"rel_path": rel, "case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["final_name"] == "%szhangtianyu123456.mp4" % TODAY.replace("-", "")


def test_hospital_id_is_locked_once_a_video_is_archived(client, make_video):
    case = make_case(client)
    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    r = client.put("/api/cases/%d" % case["id"], json=healthy_form(hospital_id="654321"))
    assert r.status_code == 409 and "住院号已锁定" in r.json()["detail"]
    r = client.put("/api/cases/%d" % case["id"], json=healthy_form())
    assert r.status_code == 200, "住院号没改，照常保存"


def test_deleting_the_last_video_unlocks_pinyin_and_hospital_id(client, make_video):
    """锁定时的提示是「先删除已归档视频」——删光之后必须真的能改。"""
    case = make_case(client)
    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    vid = client.get("/api/cases/%d" % case["id"]).json()["videos"][0]["id"]

    r = client.delete("/api/videos/%d" % vid)
    assert r.status_code == 200, r.text
    assert client.get("/api/cases/%d" % case["id"]).json()["pinyin_locked"] is False
    r = client.put("/api/cases/%d" % case["id"], json=healthy_form(hospital_id="654321"))
    assert r.status_code == 200 and r.json()["hospital_id"] == "654321"


def test_deleting_one_of_two_segments_keeps_the_lock(client, make_video):
    case = make_case(client)
    for name, secs in (("a.mp4", 6), ("b.mp4", 7)):
        client.post("/api/inbox/ingest",
                    json={"rel_path": make_video(name, seconds=secs), "case_id": case["id"]})
    vid = client.get("/api/cases/%d" % case["id"]).json()["videos"][0]["id"]
    client.delete("/api/videos/%d" % vid, headers={"X-Admin-Token": "test-token"})
    assert client.get("/api/cases/%d" % case["id"]).json()["pinyin_locked"] is True


# --- 缺项漏项（取代原审核流程） -------------------------------------------

def _missing(client, **params):
    r = client.get("/api/missing", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_review_endpoints_are_gone(client):
    case = make_case(client)
    for path in ("submit", "review", "reopen"):
        assert client.post("/api/cases/%d/%s" % (case["id"], path)).status_code in (404, 405)


def test_case_is_editable_any_time(client, make_video):
    """没有归档锁了：视频入库后表单照样能改（身份字段的锁另算）。"""
    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    client.post("/api/inbox/ingest", json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    r = client.put("/api/cases/%d" % case["id"], json=healthy_form(subjective_grade=2))
    assert r.status_code == 200 and r.json()["subjective_grade"] == 2


def test_unbuilt_registration_is_listed(client):
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    client.post("/api/schedule", json=[
        {"date": TODAY, "room": "3", "name": "李漏建", "hospital_id": "111", "first_line": "葛志强"},
        {"date": tomorrow, "room": "3", "name": "王明天", "hospital_id": "222", "first_line": "葛志强"},
    ])
    body = _missing(client)
    names = [it["name"] for it in body["items"]]
    assert names == ["李漏建"], "明天的手术还没做，不算漏"
    assert body["items"][0]["issues"][0]["code"] == "unbuilt"
    assert body["counts"]["unbuilt"] == 1


def test_new_case_lacks_video_and_form(client):
    make_case(client)
    item = _missing(client)["items"][0]
    assert [i["code"] for i in item["issues"]] == ["no_video", "form_empty"]


def test_form_gaps_are_listed_by_label(client):
    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form(age=None, tool=None))
    item = _missing(client)["items"][0]
    form = [i for i in item["issues"] if i["code"] == "form_incomplete"][0]
    assert "年龄" in form["fields"] and "插管工具" in form["fields"]
    assert form["label"] == "表单缺 %d 项" % len(form["fields"])


def test_missing_hospital_id_is_its_own_issue(client):
    case = client.post("/api/cases", json={"name": "张天宇", "surgery_date": TODAY}).json()
    client.put("/api/cases/%d" % case["id"], json=healthy_form(hospital_id=None))
    issues = _missing(client)["items"][0]["issues"]
    assert [i["code"] for i in issues] == ["no_hospital_id", "no_video"],         "住院号不应再在表单缺项里重复算一次"


def test_complete_case_drops_off_the_list(client, make_video):
    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    assert [i["code"] for i in _missing(client)["items"][0]["issues"]] == ["no_video"]
    client.post("/api/inbox/ingest", json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    body = _missing(client)
    assert body["items"] == [] and body["cases_checked"] == 1
    assert client.get("/api/cases/%d" % case["id"]).json()["complete"] is True


def test_future_cases_are_not_flagged(client):
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    make_case(client, date=tomorrow)
    assert _missing(client)["items"] == []


def test_missing_date_filter(client):
    make_case(client, date="2026-01-05", hospital_id="1")
    make_case(client, date=TODAY, hospital_id="2")
    body = _missing(client, date_from=TODAY)
    assert [it["hospital_id"] for it in body["items"]] == ["2"]


# --- 统计 -------------------------------------------------------------------

def test_overview_counts(client, make_video):
    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})

    ov = client.get("/api/stats/overview").json()
    assert ov["cases_total"] == 1 and ov["videos_total"] == 1
    assert ov["missing_video"] == 0
    assert (ov["cases_complete"], ov["cases_incomplete"], ov["schedule_unbuilt"]) == (1, 0, 0)
    assert ov["storage"]["free"] > 0


def test_weekly_tools_flags_shortfall(client):
    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    body = client.get("/api/stats/weekly-tools", params={"weeks": 2}).json()
    assert body["target"] == 10
    ue = [s for s in body["series"] if s["tool"] == "ue_vl"][0]
    assert ue["counts"][-1] == 1
    assert ue["below_target"][-1] is True, "1 例远不到每周 10 例"


def test_distribution_and_quality(client, make_video):
    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})

    dist = client.get("/api/stats/distribution").json()
    assert dist["sex"]["female"] == 1
    assert dist["age_18_65"]["count"] == 1

    q = client.get("/api/stats/video-quality").json()
    assert q["total"] == 1 and q["enabled"] is False and q["compliant"] is None


def test_weekly_report_lists_shortfalls(client):
    rep = client.get("/api/stats/weekly-report").json()
    assert rep["target_per_tool"] == 10
    assert len(rep["below_target"]) == 8, "一例都没有时八种工具全部不达标"


# --- 审计 -------------------------------------------------------------------

def test_every_write_is_audited(client, make_video):
    from app.db import SessionLocal
    from app.models import AuditLog

    case = make_case(client)
    client.put("/api/cases/%d" % case["id"], json=healthy_form())
    client.post("/api/inbox/ingest",
                json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})

    with SessionLocal() as s:
        actions = [a.action for a in s.query(AuditLog).all()]
        operators = {a.operator for a in s.query(AuditLog).all()}
    assert {"case.create", "case.save", "video.ingest"} <= set(actions)
    assert operators == {"测试录入员"}, "一期不做登录，靠这个字段追溯到人"


# --- 网页直传 ---------------------------------------------------------------

@pytest.fixture
def video_bytes(has_ffmpeg, tmp_path):
    """合成一段合规视频，返回其字节内容（不放进 inbox，模拟用户本机上的文件）。"""
    import subprocess

    def _make(seconds=6, rate=30, size="1280x720"):
        if not has_ffmpeg:
            pytest.skip("容器内没有 ffmpeg")
        out = tmp_path / ("src_%d_%d.mp4" % (seconds, rate))
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
             "-i", "testsrc=size=%s:rate=%d" % (size, rate), "-t", str(seconds),
             "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
            check=True, capture_output=True, timeout=120)
        return out.read_bytes()

    return _make


def upload(client, name, data):
    return client.post("/api/inbox/upload", params={"filename": name}, content=data,
                       headers={"Content-Type": "application/octet-stream"})


def test_upload_lands_in_inbox_then_ingests_normally(client, video_bytes):
    data = video_bytes()
    r = upload(client, "IMG_0001.mp4", data)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["rel_path"] == "IMG_0001.mp4"
    assert body["size"] == len(data)

    listed = client.get("/api/inbox").json()["items"]
    assert [i["rel_path"] for i in listed] == ["IMG_0001.mp4"]
    assert listed[0]["qc_flags"] == []

    case = make_case(client)
    r = client.post("/api/inbox/ingest", json={"rel_path": "IMG_0001.mp4", "case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["final_name"] == "%szhangtianyu123456.mp4" % TODAY.replace("-", "")


def test_upload_rejects_non_video_files(client):
    for name in ("report.pdf", "script.exe", "noext", "photo.svg"):
        r = upload(client, name, b"x" * 100)
        assert r.status_code == 400, name
        assert "不支持的文件类型" in r.json()["detail"]
    assert client.get("/api/inbox").json()["count"] == 0


def test_upload_cannot_escape_the_inbox(client, video_bytes):
    """文件名里带路径的，只取最后一段——既防 ../ 也防 Windows 的反斜杠。"""
    from app.config import settings
    data = video_bytes()
    for evil in ("../../evil.mp4", r"..\..\evil2.mp4", "/etc/evil3.mp4", r"C:\Windows\evil4.mp4"):
        r = upload(client, evil, data if evil == "../../evil.mp4" else data + evil.encode())
        assert r.status_code == 201, (evil, r.text)
        assert "/" not in r.json()["rel_path"] and "\\" not in r.json()["rel_path"]
    written = sorted(p.name for p in settings.inbox_dir.iterdir() if p.is_file())
    assert written == ["evil.mp4", "evil2.mp4", "evil3.mp4", "evil4.mp4"]
    # 收件箱之外不应多出任何文件
    assert not (settings.inbox_dir.parent / "evil.mp4").exists()


def test_upload_cannot_disguise_as_hidden_or_system_file(client, video_bytes):
    r = upload(client, ".hidden.mp4", video_bytes())
    assert r.status_code == 201
    assert r.json()["rel_path"] == "hidden.mp4", "去掉前导点，否则扫描时会被当成隐藏文件漏掉"


def test_same_name_upload_never_overwrites(client, video_bytes):
    a = upload(client, "clip.mp4", video_bytes(seconds=6)).json()
    b = upload(client, "clip.mp4", video_bytes(seconds=7)).json()
    assert a["rel_path"] == "clip.mp4"
    assert b["rel_path"] == "clip(2).mp4" and b["renamed"] is True
    assert client.get("/api/inbox").json()["count"] == 2


def test_upload_of_already_archived_content_is_rejected(client, video_bytes):
    data = video_bytes()
    upload(client, "first.mp4", data)
    case = make_case(client)
    client.post("/api/inbox/ingest", json={"rel_path": "first.mp4", "case_id": case["id"]})

    r = upload(client, "renamed_copy.mp4", data)
    assert r.status_code == 409
    assert "SHA-256" in r.json()["detail"]
    assert client.get("/api/inbox").json()["count"] == 0, "被拒收的文件不能留在收件箱"


def test_empty_upload_is_rejected(client):
    r = upload(client, "empty.mp4", b"")
    assert r.status_code == 400
    assert client.get("/api/inbox").json()["count"] == 0


def test_half_uploaded_files_are_invisible_and_cannot_be_ingested(client, make_video):
    """传了一半的文件既不能出现在列表里，也不能被绑定入库。"""
    make_video("real.mp4")
    make_video("partial.mp4", subdir=".uploading")
    make_video("thumb.mp4", subdir="@eaDir")          # 群晖索引目录
    listed = [i["rel_path"] for i in client.get("/api/inbox").json()["items"]]
    assert listed == ["real.mp4"]

    case = make_case(client)
    r = client.post("/api/inbox/ingest",
                    json={"rel_path": ".uploading/partial.mp4", "case_id": case["id"]})
    assert r.status_code == 400
    assert "上传中" in r.json()["detail"]


def test_upload_is_audited_with_operator(client, video_bytes):
    from app.db import SessionLocal
    from app.models import AuditLog
    upload(client, "a.mp4", video_bytes())
    with SessionLocal() as s:
        rows = s.query(AuditLog).filter(AuditLog.action == "video.upload").all()
    assert len(rows) == 1
    assert rows[0].operator == "测试录入员"
    assert rows[0].detail["original_name"] == "a.mp4"


# --- 群晖上的真实环境 -------------------------------------------------------
#
# 本地测试的 inbox / videos / data 都在同一个文件系统上，rename 永远成功，
# 跨挂载点那条复制路径根本走不到。NAS 上它们是三个独立挂载点，而且共享文件夹
# 开了 Windows ACL。这个 fixture 把这两点模拟出来。

import errno
import os
import subprocess


@pytest.fixture
def nas_mounts(monkeypatch):
    from app.config import settings
    roots = [str(settings.inbox_dir), str(settings.videos_dir), str(settings.data_dir)]

    def mount_of(p):
        p = str(p)
        return next((r for r in roots if p == r or p.startswith(r + os.sep)), None)

    real_rename = os.rename

    def rename(a, b, *args, **kw):
        if mount_of(a) != mount_of(b):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(a, b, *args, **kw)

    def chmod(path, *a, **kw):
        raise PermissionError(errno.EPERM, "Operation not permitted", str(path))

    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(os, "chmod", chmod)
    return settings


def _archived(settings):
    return sorted(p.name for p in settings.videos_dir.rglob("*") if p.is_file())


def test_ingest_across_mounts_on_acl_share(client, make_video, nas_mounts):
    """v0.1.2 及以前用 shutil.move，这里会因 chmod 被拒而 500，并在归档区留下副本。"""
    case = make_case(client)
    rel = make_video("rec.mp4")
    r = client.post("/api/inbox/ingest", json={"rel_path": rel, "case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert _archived(nas_mounts) == [r.json()["final_name"]], "不能留下 .part 临时文件"
    assert client.get("/api/inbox").json()["count"] == 0


def test_second_segment_across_mounts(client, make_video, nas_mounts):
    case = make_case(client)
    for name, secs in (("a.mp4", 6), ("b.mp4", 7)):
        r = client.post("/api/inbox/ingest",
                        json={"rel_path": make_video(name, seconds=secs), "case_id": case["id"]})
        assert r.status_code == 201, r.text
    stem = "%szhangtianyu123456" % TODAY.replace("-", "")
    assert _archived(nas_mounts) == [stem + "_1.mp4", stem + "_2.mp4"]


def test_copy_failure_leaves_everything_as_it_was(client, make_video, nas_mounts, monkeypatch):
    import shutil
    case = make_case(client)
    stem = "%szhangtianyu123456" % TODAY.replace("-", "")
    client.post("/api/inbox/ingest", json={"rel_path": make_video("a.mp4"), "case_id": case["id"]})
    rel = make_video("b.mp4", seconds=7)

    def full(src, dst, *a, **kw):
        open(dst, "wb").write(b"half")               # 写了一半磁盘满了
        raise OSError(errno.ENOSPC, "No space left on device", str(dst))
    monkeypatch.setattr(shutil, "copyfile", full)

    r = client.post("/api/inbox/ingest", json={"rel_path": rel, "case_id": case["id"]})
    assert r.status_code == 400
    assert "磁盘空间不足" in r.json()["detail"] and "仍在收件箱" in r.json()["detail"]
    assert _archived(nas_mounts) == [stem + ".mp4"], "第一段的回改必须撤回，半截文件必须清掉"
    videos = client.get("/api/cases/%d" % case["id"]).json()["videos"]
    assert [v["final_name"] for v in videos] == [stem + ".mp4"]
    assert client.get("/api/inbox").json()["count"] == 1


def test_leftover_from_a_failed_attempt_is_taken_over(client, make_video, nas_mounts):
    """旧版本入库失败时会在归档区留下一份完整副本，重试就卡在「归档目标已存在」。
    内容一字不差且库里没有记录的，直接接管。"""
    import shutil
    case = make_case(client)
    rel = make_video("rec.mp4")
    target = nas_mounts.videos_dir / TODAY[:4] / TODAY[5:7] / (
        "%szhangtianyu123456.mp4" % TODAY.replace("-", ""))
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(nas_mounts.inbox_dir / rel), str(target))

    r = client.post("/api/inbox/ingest", json={"rel_path": rel, "case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert client.get("/api/inbox").json()["count"] == 0
    assert len(client.get("/api/cases/%d" % case["id"]).json()["videos"]) == 1


def test_different_file_at_the_target_is_never_overwritten(client, make_video, nas_mounts):
    case = make_case(client)
    rel = make_video("rec.mp4")
    target = nas_mounts.videos_dir / TODAY[:4] / TODAY[5:7] / (
        "%szhangtianyu123456.mp4" % TODAY.replace("-", ""))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"something else")

    r = client.post("/api/inbox/ingest", json={"rel_path": rel, "case_id": case["id"]})
    assert r.status_code == 400 and "归档目标已存在" in r.json()["detail"]
    assert target.read_bytes() == b"something else"


def test_delete_video_across_mounts(client, make_video, nas_mounts):
    case = make_case(client)
    client.post("/api/inbox/ingest", json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    vid = client.get("/api/cases/%d" % case["id"]).json()["videos"][0]["id"]
    r = client.delete("/api/videos/%d" % vid, headers={"X-Admin-Token": "test-token"})
    assert r.status_code == 200, r.text
    assert _archived(nas_mounts) == []
    assert len(list((nas_mounts.data_dir / "trash").iterdir())) == 1


# --- 手机录的 .MOV ------------------------------------------------------------

@pytest.mark.parametrize("vargs", [
    ["-c:v", "libx264", "-pix_fmt", "yuv420p"],                                   # 「兼容性最佳」
    ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",              # 「高效」HEVC 10bit
     "-x265-params", "log-level=error"],
], ids=["h264", "hevc10"])
def test_phone_mov_with_chinese_name_ingests(client, nas_mounts, vargs):
    name = "张宇坤30247272.MOV"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=1920x1080:rate=30", "-f", "lavfi", "-i", "sine=f=440",
                    "-t", "6", *vargs, "-c:a", "aac", str(nas_mounts.inbox_dir / name)],
                   check=True, capture_output=True, timeout=120)
    item = client.get("/api/inbox").json()["items"][0]
    assert item["name"] == name
    assert item["qc_flags"] == []
    assert item["playable"] is False

    case = client.post("/api/cases", json={"name": "张宇坤", "hospital_id": "30247272",
                                          "surgery_date": TODAY}).json()
    r = client.post("/api/inbox/ingest", json={"rel_path": name, "case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["final_name"] == "%szhangyukun30247272.mov" % TODAY.replace("-", "")
    assert client.get("/api/cases/%d" % case["id"]).json()["videos"][0]["has_thumbnail"]


# --- 删除病例 -----------------------------------------------------------------

ADMIN = {}   # 删除已不需要口令，保留变量只为少改用例


def test_delete_case_needs_no_admin_token(client):
    """科室要求删除不设口令（2026-09-28）；重新开启已归档病例仍要口令。"""
    case = make_case(client)
    assert client.delete("/api/cases/%d" % case["id"]).status_code == 200
    assert client.get("/api/cases/%d" % case["id"]).status_code == 404


def test_delete_case_removes_its_schedule_row(client):
    """已建档的登记删不掉，只能删病例——病例删了，登记行要跟着走。"""
    client.post("/api/schedule", json=[{"date": TODAY, "room": "3", "name": "张天宇",
                                        "hospital_id": "123456", "first_line": "葛志强"}])
    sch = client.get("/api/schedule", params={"date": TODAY}).json()[0]
    case = client.post("/api/cases", json={"name": "张天宇", "hospital_id": "123456",
                                          "surgery_date": TODAY, "schedule_id": sch["id"]}).json()
    assert client.delete("/api/schedule/%d" % sch["id"]).status_code == 409

    r = client.delete("/api/cases/%d" % case["id"], headers=ADMIN)
    assert r.status_code == 200, r.text
    assert client.get("/api/cases/%d" % case["id"]).status_code == 404
    assert client.get("/api/schedule", params={"date": TODAY}).json() == []


def test_delete_case_moves_videos_to_trash_across_mounts(client, make_video, nas_mounts):
    case = make_case(client)
    for name, secs in (("a.mp4", 6), ("b.mp4", 7)):
        client.post("/api/inbox/ingest",
                    json={"rel_path": make_video(name, seconds=secs), "case_id": case["id"]})
    r = client.delete("/api/cases/%d" % case["id"], headers=ADMIN)
    assert r.status_code == 200 and r.json()["videos_moved"] == 2, r.text
    assert _archived(nas_mounts) == []
    assert len(list((nas_mounts.data_dir / "trash").iterdir())) == 2
    # 同一文件可以重新入库（库里已无记录）
    assert client.get("/api/cases", params={"q": "zhangtianyu"}).json()["total"] == 0


def test_failed_video_move_keeps_the_case_intact(client, make_video, nas_mounts, monkeypatch):
    import shutil
    case = make_case(client)
    client.post("/api/inbox/ingest", json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    before = _archived(nas_mounts)

    def boom(*a, **kw):
        raise PermissionError(errno.EACCES, "Permission denied", "/data/trash")
    monkeypatch.setattr(shutil, "copyfile", boom)
    r = client.delete("/api/cases/%d" % case["id"], headers=ADMIN)
    assert r.status_code == 500 and "病例未删除" in r.json()["detail"]
    assert _archived(nas_mounts) == before
    assert len(client.get("/api/cases/%d" % case["id"]).json()["videos"]) == 1


def test_case_delete_is_audited(client):
    case = make_case(client)
    client.delete("/api/cases/%d" % case["id"], headers=ADMIN)
    from app.db import SessionLocal
    from app.models import AuditLog
    with SessionLocal() as s:
        row = s.query(AuditLog).filter(AuditLog.action == "case.delete").one()
    assert row.detail["name"] == "张天宇" and row.operator == "测试录入员"



# --- 术前登记：二线/一线、编辑、名单 ---------------------------------------

def _sch(**kw):
    row = {"date": TODAY, "room": "E03", "name": "张天宇", "hospital_id": "123456",
           "surgery_name": "显微喉镜下咽部病损切除术", "second_line": "韩园", "first_line": "葛志强"}
    row.update(kw)
    return row


def test_registration_needs_second_or_first_line(client):
    r = client.post("/api/schedule", json=[
        _sch(name="甲甲", hospital_id="1", second_line=None, first_line=None),
        _sch(name="乙乙", hospital_id="2", second_line="韩园", first_line=None),
        _sch(name="丙丙", hospital_id="3", second_line=None, first_line="葛志强"),
    ]).json()
    assert r["created"] == 2
    assert [(e["row"], e["message"]) for e in r["errors"]] == [(1, "二线、一线至少填一个")]


def test_blank_name_is_a_row_error_not_a_failed_batch(client):
    r = client.post("/api/schedule", json=[_sch(name="  "), _sch(name="李四", hospital_id="9")])
    assert r.status_code == 201, r.text
    assert r.json()["created"] == 1 and r.json()["errors"][0]["message"] == "姓名必填"


def test_legacy_combined_value_is_split(client):
    """还开着旧页面的浏览器会发「主麻」：斜杠前二线、后一线（PB01 确认的科室写法）。"""
    client.post("/api/schedule", json=[{"date": TODAY, "room": "E03", "name": "张天宇",
                                        "anesthesiologist": "韩园/葛志强"}])
    row = client.get("/api/schedule", params={"date": TODAY}).json()[0]
    assert (row["second_line"], row["first_line"], row["anesthesiologist"]) == ("韩园", "葛志强", "韩园/葛志强")


def test_room_spelling_is_normalised(client):
    client.post("/api/schedule", json=[_sch(room="j1"), _sch(room=" e3 ", name="李四", hospital_id="9"),
                                       _sch(room="pde3", name="王五", hospital_id="8"),
                                       _sch(room="J06", name="赵六", hospital_id="7")])
    rooms = sorted(r["room"] for r in client.get("/api/schedule", params={"date": TODAY}).json())
    assert rooms == ["E03", "J01", "J06", "PDE3"], "J06 不在目录里也照收（新术间）"


def test_edit_a_registration(client):
    client.post("/api/schedule", json=[_sch()])
    sid = client.get("/api/schedule", params={"date": TODAY}).json()[0]["id"]
    r = client.put("/api/schedule/%d" % sid, json=_sch(room="E04", name="张天雨",
                                                      second_line="徐静", first_line="盛新芳"))
    assert r.status_code == 200, r.text
    row = r.json()
    assert (row["room"], row["name"], row["second_line"], row["first_line"]) == ("E04", "张天雨", "徐静", "盛新芳")
    assert row["anesthesiologist"] == "徐静/盛新芳"


def test_edit_still_needs_second_or_first_line(client):
    client.post("/api/schedule", json=[_sch()])
    sid = client.get("/api/schedule", params={"date": TODAY}).json()[0]["id"]
    r = client.put("/api/schedule/%d" % sid, json=_sch(second_line="", first_line=""))
    assert r.status_code == 400 and "至少填一个" in r.json()["detail"]


def test_edit_cannot_collide_with_another_registration(client):
    client.post("/api/schedule", json=[_sch(), _sch(name="李四", hospital_id="999")])
    rows = {r["name"]: r for r in client.get("/api/schedule", params={"date": TODAY}).json()}
    r = client.put("/api/schedule/%d" % rows["李四"]["id"], json=_sch(name="李四", hospital_id="123456"))
    assert r.status_code == 409 and "不能重复" in r.json()["detail"]


def test_edit_can_move_to_another_day(client):
    client.post("/api/schedule", json=[_sch()])
    sid = client.get("/api/schedule", params={"date": TODAY}).json()[0]["id"]
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert client.put("/api/schedule/%d" % sid, json=_sch(date=tomorrow)).status_code == 200
    assert client.get("/api/schedule", params={"date": TODAY}).json() == []
    assert len(client.get("/api/schedule", params={"date": tomorrow}).json()) == 1


def _built(client, **kw):
    client.post("/api/schedule", json=[_sch(**kw)])
    sch = client.get("/api/schedule", params={"date": TODAY}).json()[0]
    case = client.post("/api/cases", json={
        "name": sch["name"], "hospital_id": sch["hospital_id"], "surgery_date": TODAY,
        "room": sch["room"], "surgery_name": sch["surgery_name"], "second_line": sch["second_line"],
        "first_line": sch["first_line"], "schedule_id": sch["id"]}).json()
    return sch, case


def test_case_gets_both_lines_on_creation(client):
    _, case = _built(client)
    assert (case["second_line"], case["first_line"], case["anesthesiologist"]) == ("韩园", "葛志强", "韩园/葛志强")


def test_edit_propagates_to_the_case(client):
    sch, case = _built(client)
    r = client.put("/api/schedule/%d" % sch["id"],
                   json=_sch(room="E05", name="张天雨", surgery_name="双侧扁桃体切除术",
                             second_line="徐静", first_line="盛新芳"))
    assert r.status_code == 200, r.text
    c = client.get("/api/cases/%d" % case["id"]).json()
    assert (c["room"], c["name"], c["surgery_name"], c["second_line"], c["first_line"]) == \
        ("E05", "张天雨", "双侧扁桃体切除术", "徐静", "盛新芳")
    assert c["name_pinyin"] == "zhangtianyu", "改了姓名，还没视频的拼音跟着重转"


def test_edit_corrects_archived_identity(client, make_video):
    sch, case = _built(client)
    client.post("/api/inbox/ingest", json={"rel_path": make_video("v.mp4"), "case_id": case["id"]})
    for change in ({"hospital_id": "654321"}, {"name": "李四"},
                   {"date": (dt.date.today() - dt.timedelta(days=1)).isoformat()}):
        r = client.put("/api/schedule/%d" % sch["id"], json=_sch(**change))
        assert r.status_code == 200, (change, r.text)
        current = client.get("/api/cases/%d" % case["id"]).json()
        assert current['hospital_id'] == _sch(**change)['hospital_id']
        assert current['name'] == _sch(**change)['name']
        assert current['surgery_date'] == _sch(**change)['date']
        assert client.get('/api/videos/%d/file' % current['videos'][0]['id']).status_code == 200
    # 不进文件名的照改
    r = client.put("/api/schedule/%d" % sch["id"], json=_sch(room="E09", first_line="盛新芳"))
    assert r.status_code == 200
    assert client.get("/api/cases/%d" % case["id"]).json()["first_line"] == "盛新芳"
    # 读音不变的错别字也放行
    r = client.put("/api/schedule/%d" % sch["id"], json=_sch(name="张天雨"))
    assert r.status_code == 200 and client.get("/api/cases/%d" % case["id"]).json()["name"] == "张天雨"


def test_stale_case_page_cannot_overwrite_registration_edits(client):
    """病例页不含手术间/二线/一线，开着很久的病例页保存时不能把登记页刚改的值盖回去。"""
    sch, case = _built(client)
    client.put("/api/schedule/%d" % sch["id"], json=_sch(room="E09", first_line="盛新芳"))
    client.put("/api/cases/%d" % case["id"], json=healthy_form(room="E03", anesthesiologist="韩园/葛志强"))
    c = client.get("/api/cases/%d" % case["id"]).json()
    assert (c["room"], c["first_line"]) == ("E09", "盛新芳")


def test_roster_is_served(client):
    r = client.get("/api/roster").json()
    sites = {s["site"]: s for s in r["sites"]}
    assert [a["area"] for a in sites["浦江"]["areas"]] == ["E", "Y", "J", "M"]
    people = r["people"]
    assert people and all(p["first_line"] or p["second_line"] for p in people)
    assert all(p["tier"] in ("senior", "doctor", "nurse") for p in people)
    assert not any("工号" in p or "job_id" in p for p in people), "不能把工号带进来"
    letters = [p["letter"] for p in people]
    assert letters == sorted(letters, key=lambda x: (x == "#", x)), "A–Z，# 最后"
    assert all(p["initials"] and p["pinyin"] for p in people if p["letter"] != "#")


# --- 手术名称候选 -------------------------------------------------------------

def test_surgery_names_merge_snapshot_and_our_history(client):
    import json
    from app.config import settings
    override = settings.data_dir / "surgeries.json"
    override.write_text(json.dumps({"version": "测试", "surgeries": [
        {"name": "双侧扁桃体切除术", "post_op": 50, "pre_op": 2}, {"name": "鼻内镜下鼻窦开放术", "post_op": 30},
        {"name": " 双侧扁桃体切除术 ", "post_op": 5}]}, ensure_ascii=False), encoding="utf-8")
    try:
        client.post("/api/schedule", json=[_sch(surgery_name="支撑喉镜下声带肿物切除术"),
                                           _sch(surgery_name="鼻内镜下鼻窦开放术", name="李四", hospital_id="9")])
        items = client.get("/api/surgery-names").json()["items"]
        by = {it["name"]: it for it in items}
        assert (by["双侧扁桃体切除术"]["post_op"], by["双侧扁桃体切除术"]["pre_op"]) == (55, 2), "首尾空白归一后合并"
        assert by["支撑喉镜下声带肿物切除术"]["ours"] == 1, "本系统新填的名称也进候选"
        assert (by["鼻内镜下鼻窦开放术"]["post_op"], by["鼻内镜下鼻窦开放术"]["ours"]) == (30, 1)
        assert [it["ours"] > 0 for it in items] == [True, True, False], "本系统用过的排前面"
        hits = client.get("/api/surgery-names", params={"q": "bt"}).json()["items"]
        assert [it["name"] for it in hits] == ["双侧扁桃体切除术"], "拼音首字母子串也能搜到"
        hits = client.get("/api/surgery-names", params={"q": "鼻 kf"}).json()["items"]
        assert [it["name"] for it in hits] == ["鼻内镜下鼻窦开放术"], "多个词要同时命中"
    finally:
        override.unlink()


def test_surgery_search_on_the_real_snapshot(client):
    """随包快照近两万条：检索要快，常用术式要排前面。"""
    import time
    body = client.get("/api/surgery-names", params={"limit": 5}).json()
    assert body["version"] and body["total"] > 18000
    assert len(body["items"]) == 5
    t0 = time.time()
    hits = client.get("/api/surgery-names", params={"q": "xwhj", "limit": 20}).json()["items"]
    assert time.time() - t0 < 1.0
    assert hits and all("喉镜" in it["name"] or "xwhj" in it["name"].lower() for it in hits)
    hits = client.get("/api/surgery-names", params={"q": "扁桃体 等离子"}).json()["items"]
    assert hits and all("扁桃体" in it["name"] and "等离子" in it["name"] for it in hits)
    assert not any(it["name"][:5].isdigit() for it in
                   client.get("/api/surgery-names", params={"q": "颞骨 咽旁", "limit": 200}).json()["items"])
