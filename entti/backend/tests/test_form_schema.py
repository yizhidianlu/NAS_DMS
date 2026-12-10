import pytest

from app.services import form_schema as fs


@pytest.fixture(scope="module")
def schema():
    return fs.load_schema()


def healthy(**kw):
    """一位各方面都正常的患者：所有条件组都选「无」。"""
    a = {
        "name": "张天宇", "name_pinyin": "zhangtianyu", "age": 40, "sex": "female",
        "height_cm": 165, "weight_kg": 55, "hospital_id": "123456",
        "surgery_date": "2026-09-18", "asa": "I",
        "prior_difficult_intubation": False,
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
    }
    a.update(kw)
    return a


# --- 结构完整性 -------------------------------------------------------------

def test_schema_loads_and_has_every_section(schema):
    ids = [s["id"] for s in schema["sections"]]
    for need in ("demographics", "airway_measurements", "special_history",
                 "external_indicators", "airway_disease", "physiology",
                 "post_objective", "post_subjective"):
        assert need in ids


def test_every_severity_label_is_valid(schema):
    bad = []
    for sec in schema["sections"]:
        for f in sec.get("fields", []):
            for item in f.get("items", []):
                if item.get("severity") and item["severity"] not in fs.SEVERITY_RANK:
                    bad.append(item["key"])
                for o in (item.get("grades") or {}).get("options", []):
                    if o.get("severity") and o["severity"] not in fs.SEVERITY_RANK:
                        bad.append(o["value"])
    assert bad == []


def test_graded_items_never_carry_their_own_severity(schema):
    """带程度的项，严重度只能挂在程度选项上，否则聚合会算两次。"""
    for sec in schema["sections"]:
        for f in sec.get("fields", []):
            for item in f.get("items", []):
                if item.get("grades"):
                    assert "severity" not in item, item["key"]


def test_measurement_fields_are_always_visible(schema):
    """甲颏距离与 Mallampati 必须是常显必填，否则正常患者算不出 DIFFMASK。"""
    sec = [s for s in schema["sections"] if s["id"] == "airway_measurements"][0]
    keys = {f["key"]: f for f in sec["fields"]}
    assert set(keys) == {"thyromental", "mallampati"}
    assert all(f["required"] for f in keys.values())
    assert all(f["type"] == "radio" for f in keys.values())


def test_thyromental_and_mallampati_bands_match_diffmask(schema):
    sec = [s for s in schema["sections"] if s["id"] == "airway_measurements"][0]
    keys = {f["key"]: f for f in sec["fields"]}
    assert [o["value"] for o in keys["thyromental"]["options"]] == [">6.5", "6.0-6.5", "<6.0"]
    assert [o["value"] for o in keys["mallampati"]["options"]] == ["I", "II", "III", "IV"]


def test_tve_row_points_match_the_printed_scale(schema):
    sec = [s for s in schema["sections"] if s["id"] == "tve_endoscopy"][0]
    rows = [f for f in sec["fields"] if f["key"] == "tve_lesions"][0]["rows"]
    pts = dict((r["key"], r["points"]) for r in rows)
    assert pts == {"hypopharynx": 0, "supraglottic": 2, "arytenoids": 1,
                   "vocal_cords": 0, "vestibular_folds": 1, "epiglottis": 0}


# --- 校验 -------------------------------------------------------------------

def test_healthy_patient_passes(schema):
    assert fs.validate(healthy(), schema) == []


def test_gate_yes_but_nothing_ticked_is_an_error(schema):
    errs = fs.validate(healthy(has_external_indicators=True, external_indicators=[]), schema)
    assert any(e["field"] == "external_indicators" for e in errs)


def test_gate_no_but_items_ticked_is_an_error(schema):
    errs = fs.validate(healthy(has_trauma=False, trauma=["skin_only"]), schema)
    assert any(e["field"] == "trauma" for e in errs)


def test_graded_item_without_grade_is_an_error(schema):
    errs = fs.validate(healthy(has_special_history=True, special_history=["osa"]), schema)
    assert any(e["field"] == "osa_grade" for e in errs)


def test_single_select_group_rejects_two(schema):
    errs = fs.validate(healthy(has_radiotherapy=True,
                               radiotherapy=["no_changes", "with_changes"]), schema)
    assert any(e["field"] == "radiotherapy" and "只能选择一项" in e["message"] for e in errs)


def test_hospital_id_accepts_text(schema):
    errs = fs.validate(healthy(hospital_id="A123456"), schema)
    assert not any(e["field"] == "hospital_id" for e in errs)


def test_attempts_must_equal_n1_plus_one(schema):
    assert fs.validate(healthy(attempts=3, ids_n1=2), schema) == []
    errs = fs.validate(healthy(attempts=3, ids_n1=0), schema)
    assert any(e["field"] == "attempts" for e in errs)


def test_missing_required_is_reported(schema):
    a = healthy()
    del a["tool"]
    assert any(e["field"] == "tool" for e in fs.validate(a, schema))


# --- 展平 -------------------------------------------------------------------

def test_flatten_passes_through_plain_fields(schema):
    flat = fs.flatten(healthy(), schema)
    assert flat["age"] == 40 and flat["sex"] == "female"
    assert flat["thyromental"] == ">6.5" and flat["mallampati"] == "I"


def test_flatten_emits_from_ticked_items(schema):
    flat = fs.flatten(healthy(has_external_indicators=True,
                              external_indicators=["head_neck_rom", "buck_teeth", "beard"]),
                      schema)
    assert flat["head_neck_rom_le80"] is True
    assert flat["buck_teeth"] is True
    assert flat["beard"] is True


def test_flatten_emits_from_the_chosen_grade(schema):
    flat = fs.flatten(healthy(has_external_indicators=True,
                              external_indicators=["mandible_retrusion"],
                              mandible_retrusion_grade="severe"), schema)
    assert flat["mandible_retrusion"] == "severe"


def test_flatten_omits_unticked_keys_entirely(schema):
    """未勾选就不写键——评分模块靠这个区分「没这个问题」和「没填」。"""
    flat = fs.flatten(healthy(), schema)
    for k in ("head_neck_rom_le80", "beard", "buck_teeth", "snoring", "osa"):
        assert k not in flat


def test_flatten_respects_the_gate(schema):
    """gate 关着时，即使 answers 里残留着勾选项也不应生效。"""
    flat = fs.flatten(healthy(has_external_indicators=False,
                              external_indicators=["beard"]), schema)
    assert "beard" not in flat


# --- 严重度聚合 -------------------------------------------------------------

def test_healthy_patient_has_no_severity(schema):
    assert fs.severity_summary(healthy(), schema) == {
        "anatomy": "none", "pathology": "none", "physiology": "none"}


def test_measurement_fields_feed_anatomy_severity(schema):
    assert fs.severity_summary(healthy(mallampati="IV"), schema)["anatomy"] == "severe"
    assert fs.severity_summary(healthy(thyromental="6.0-6.5"), schema)["anatomy"] == "moderate"


def test_category_takes_the_highest_not_the_last(schema):
    a = healthy(has_external_indicators=True,
                external_indicators=["loose_teeth", "macroglossia", "short_neck"])
    assert fs.severity_summary(a, schema)["anatomy"] == "severe"


def test_severity_lands_in_the_right_category(schema):
    a = healthy(has_airway_disease=True, airway_disease=["nasopharyngeal_mass"],
                has_physiology=True, physiology=["full_stomach"])
    sev = fs.severity_summary(a, schema)
    assert sev["pathology"] == "mild"
    assert sev["physiology"] == "severe"
    assert sev["anatomy"] == "none"


def test_graded_severity_uses_the_selected_grade(schema):
    mild = healthy(has_airway_disease=True, airway_disease=["supraglottic_mass"],
                   supraglottic_mass_grade="clear")
    bad = healthy(has_airway_disease=True, airway_disease=["supraglottic_mass"],
                  supraglottic_mass_grade="obstructing")
    assert fs.severity_summary(mild, schema)["pathology"] == "moderate"
    assert fs.severity_summary(bad, schema)["pathology"] == "severe"


def test_severity_detail_lists_what_drove_the_grade(schema):
    a = healthy(has_physiology=True, physiology=["full_stomach", "neuro_injury"])
    det = fs.severity_detail(a, schema)
    labels = [d["label"] for d in det["physiology"]]
    assert "饱胃" in labels and "神经损伤" in labels
    assert det["anatomy"] == []


# --- 端到端 -----------------------------------------------------------------

def test_compute_case_healthy_is_grade_1a(schema):
    out = fs.compute_case(healthy(), schema)
    assert out["errors"] == []
    assert out["scores"]["suggested_grade"]["grade"] == "1A"
    assert out["scores"]["wilson"]["score"] == 0
    assert out["scores"]["daps"]["status"] == "not_assessed"
    assert out["form_version"] == "9.16-r10"


def test_compute_case_difficult_airway(schema):
    a = healthy(
        age=68, sex="male", height_cm=170, weight_kg=105,
        mallampati="IV", thyromental="<6.0",
        prior_difficult_intubation=True,
        has_special_history=True, special_history=["snoring", "osa"],
        osa_grade="ahi_gt30",
        has_external_indicators=True,
        external_indicators=["beard", "head_neck_rom", "mandible_retrusion"],
        mandible_retrusion_grade="severe",
        has_airway_disease=True, airway_disease=["supraglottic_mass"],
        supraglottic_mass_grade="obstructing",
        tve_viewing_restriction="ge50", tve_pharyngeal_secretion=True,
        tool="flexible", subjective_grade=3,
    )
    out = fs.compute_case(a, schema)
    assert out["errors"] == []
    assert out["severity"]["anatomy"] == "severe"
    assert out["severity"]["pathology"] == "severe"
    assert out["scores"]["suggested_grade"]["grade"] == "3"
    assert out["scores"]["tve"]["band"] == "风险最高"
    # Wilson 只拿到 4 分（体重 1 + 头颈活动度 1 + 严重下颌退缩 2）= 中风险，
    # 而 TVE 已是「风险最高」。Wilson 是直接喉镜时代的工具，对这类以病理性
    # 遮挡为主的困难气道明显不敏感——正是细则 v0.5 开篇所说的局面。
    # 面板上把几个量表并排呈现，就是为了让这种分歧暴露出来而不是被平均掉。
    assert out["scores"]["wilson"]["score"] == 4
    assert out["scores"]["wilson"]["band"] == "中风险"
    # 建议分级永远带着草案标记
    assert out["scores"]["suggested_grade"]["status"] == "draft_needs_clinical_review"


def test_compute_case_reports_errors_without_raising(schema):
    out = fs.compute_case(healthy(hospital_id="X1", height_cm=0), schema)
    assert any(e["field"] == "height_cm" for e in out["errors"])
    assert "scores" in out
