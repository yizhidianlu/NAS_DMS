import datetime as dt

import pytest
from sqlalchemy import insert

from app.db import SessionLocal
from app.models import Case
from app.services.form_schema import load_schema
from tests.test_api import healthy_form, make_case


def criterion(field, op, value=None):
    return {"field": field, "op": op, "value": value}


def query(client, *filters, **params):
    response = client.post("/api/cases/search", params=params, json={"filters": filters})
    assert response.status_code == 200, response.text
    return response.json()


def saved(client, name, hid, **values):
    record = make_case(client, name, hid)
    answers = healthy_form(name=name, name_pinyin=record["name_pinyin"], hospital_id=hid, **values)
    response = client.put("/api/cases/" + str(record["id"]), json=answers)
    assert response.status_code == 200, response.text
    return response.json()


def test_catalog_and_sql_cover_every_form_section(client):
    response = client.get("/api/cases/search-fields")
    assert response.status_code == 200
    sections = response.json()["sections"]
    schema = load_schema()["sections"]
    assert [s["id"] for s in schema] == [s["id"] for s in sections]
    keys = []
    for section, definition in zip(sections, schema):
        fields = {f["key"]: f for f in section["fields"]}
        keys.extend(fields)
        for f in definition["fields"]:
            key = f["key"]
            if f["type"] == "side_matrix":
                for row in f["rows"]:
                    assert fields[key + "." + row["key"]]["type"] == "multi"
            else:
                assert key in fields
            if f["type"] == "checkbox_group":
                assert f["gate"]["key"] in fields
                assert [v["value"] for v in fields[key]["options"]] == [i["key"] for i in f["items"]]
                for item in f["items"]:
                    if "grades" in item:
                        assert [v["value"] for v in fields[item["grades"]["key"]]["options"]] == [
                            o["value"] for o in item["grades"]["options"]]
        # All expressions must compile in combination and run on the actual SQLite DB.
        assert query(client, *(criterion(key, "present") for key in fields))["total"] == 0
    assert len(set(keys)) == len(keys)


def test_typed_filters_combine_with_quick_filters_and_pagination(client):
    values = dict(age=50.5, diagnosis="记录50%_已核对", has_airway_disease=True,
                  airway_disease=["hypopharyngeal_mass", "supraglottic_mass"],
                  supraglottic_mass_grade="obstructing", tool=["ue_vl", "flexible"],
                  tve_lesions={"hypopharynx": ["L", "R"]}, daps_dyspnea=False)
    first = saved(client, "合成甲", "012345", **values)
    second = saved(client, "合成乙", "012346", **dict(values, age=55))
    saved(client, "合成丙", "012347", **dict(values, diagnosis="记录50XX已核对", age=50))
    synthetic_filters = [
        criterion("diagnosis", "contains", "50%_"), criterion("age", "range", {"min": 50.5, "max": 55}),
        criterion("has_airway_disease", "eq", True),
        criterion("airway_disease", "all", ["hypopharyngeal_mass", "supraglottic_mass"]),
        criterion("supraglottic_mass_grade", "eq", "obstructing"),
        criterion("tve_lesions.hypopharynx", "all", ["L", "R"]),
        criterion("daps_dyspnea", "eq", False), criterion("ids_n4", "eq", 0),
        criterion("tool", "all", ["flexible", "ue_vl"]),
        criterion("surgery_date", "range", {"min": first["surgery_date"], "max": first["surgery_date"]}),
        criterion("bmi", "range", {"max": 20.2}), criterion("score_ids", "range", {"min": 0, "max": 0}),
    ]
    for page, expected in [(1, second), (2, first)]:
        result = query(client, *synthetic_filters, q="合成", tool="flexible", size=1, page=page)
        assert result["total"] == 2 and [r["id"] for r in result["items"]] == [expected["id"]]
    assert query(client, *synthetic_filters, tool="not-selected")["total"] == 0
    assert query(client, criterion("tool", "any", ["tuoren_vl", "flexible"]))["total"] == 3


def test_hidden_old_grades_and_inapplicable_answers(client):
    old = saved(client, "合成甲", "0101", has_airway_disease=True, airway_disease=["vocal_cord_mass"],
                vocal_cord_mass_grade="lt50_upper")
    new = saved(client, "合成乙", "0102", has_airway_disease=True, airway_disease=["vocal_cord_mass"],
                vocal_cord_mass_grade="gt75", ids_abandoned=True)
    saved(client, "合成丙", "0103", has_airway_disease=False, airway_disease=["vocal_cord_mass"],
          vocal_cord_mass_grade="lt50_upper")  # Hidden/stale draft.
    saved(client, "合成丁", "0104", has_airway_disease=True, airway_disease=["hypopharyngeal_mass"],
          vocal_cord_mass_grade="lt50_upper")
    missing = saved(client, "合成戊", "0105", has_airway_disease=True, airway_disease=["vocal_cord_mass"])
    for filter_, expected in [
        (criterion("vocal_cord_mass_grade", "eq", "lt50_upper"), old),
        (criterion("vocal_cord_mass_grade", "missing"), missing),
        (criterion("score_ids.status", "eq", "abandoned"), new),
    ]:
        assert [c["id"] for c in query(client, filter_)["items"]] == [expected["id"]]
    assert query(client, criterion("suggested_grade", "eq", "pending"))["total"] == 2


def test_false_zero_blank_and_old_storage(client):
    a = make_case(client, "合成甲", "00012")
    b = make_case(client, "合成乙", "10012")
    with SessionLocal() as db:
        arow, brow = db.get(Case, a["id"]), db.get(Case, b["id"])
        arow.form_json = {"name": "旧姓名", "hospital_id": "错号", "tool": "ue_vl", "age": "0",
                          "prior_difficult_intubation": False, "ids_n6": 0}
        brow.form_json = {"age": "非数字", "tool": None, "diagnosis": "  "}
        brow.tool = "ue_vl"  # Explicit null in the form takes precedence.
        arow.special_notes = ["awake_intubation"]
        db.commit()
    for c in (criterion("tool", "all", ["ue_vl"]), criterion("age", "range", {"max": 0}),
              criterion("prior_difficult_intubation", "eq", False), criterion("ids_n6", "present"),
              criterion("hospital_id", "contains", "00012"), criterion("name", "contains", "合成甲"),
              criterion("special_notes", "any", ["awake_intubation"])):
        assert [r["id"] for r in query(client, c)["items"]] == [a["id"]]
    assert query(client, criterion("prior_difficult_intubation", "missing"))["items"][0]["id"] == b["id"]
    assert query(client, criterion("diagnosis", "missing"))["total"] == 2
    assert query(client, criterion("age", "missing"))["total"] == 1
    with SessionLocal() as db:
        row = db.get(Case, b["id"])
        row.form_json = {}
        db.commit()
    assert query(client, criterion("tool", "any", ["ue_vl"]))["total"] == 2


@pytest.mark.parametrize("bad", [
    criterion("not_a_field", "contains", "x"), criterion("name", "contains", ["x"]),
    criterion("age", "range", {"max": False}), criterion("age", "range", {"min": 2, "max": 1}),
    criterion("age", "range", {}), criterion("surgery_date", "range", {"min": "2026-02-30"}),
    criterion("ids_n5", "eq", False), criterion("tool", "all", []),
    criterion("tool", "any", ["unknown"]), criterion("diagnosis", "missing", "x"),
])
def test_invalid_criteria_return_422(client, bad):
    assert client.post("/api/cases/search", json={"filters": [bad]}).status_code == 422


def test_full_text_combination_and_sort_apply_before_page_limit(client):
    with SessionLocal() as db:
        db.execute(insert(Case), [
            dict(name="合成批量", name_pinyin="hechengpiliang", subject_code=f"F{i:04}",
                 surgery_date=dt.date(2031, 1, 1), attempts=i, form_json={"age": i // 2000})
            for i in range(2003)
        ])
        db.commit()
    result = query(client, criterion("age", "range", {"min": 1}), q="hecheng", size=1, page=2,
                   sort_by="attempts", sort_dir="asc")
    assert result["total"] == 3 and result["items"][0]["attempts"] == 2001
