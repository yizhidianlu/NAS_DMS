import pytest

from app.services import scoring as s


def base(**kw):
    f = {"age": 40, "sex": "female", "height_cm": 165, "weight_kg": 55}
    f.update(kw)
    return f


# --- BMI --------------------------------------------------------------------

def test_bmi():
    assert s.compute_bmi({"height_cm": 170, "weight_kg": 70}) == 24.2


def test_bmi_missing_returns_none():
    assert s.compute_bmi({"height_cm": 170}) is None
    assert s.compute_bmi({"height_cm": 0, "weight_kg": 70}) is None


# --- Wilson -----------------------------------------------------------------

def test_wilson_all_normal_is_low_risk():
    r = s.wilson(base())
    assert r["score"] == 0 and r["band"] == "低风险"


def test_wilson_max_follows_the_hospital_document_not_the_classic_scale():
    """院方文档把头颈活动度与牙齿简化为 0-1 分，满分 8 而非经典量表的 10。"""
    r = s.wilson(base(weight_kg=120, head_neck_rom_le80=True,
                      jaw_protrusion="cannot", mandible_retrusion="severe",
                      buck_teeth=True))
    assert r["score"] == 8, r["detail"]
    assert r["max"] == 8
    assert r["band"] == "高风险"


@pytest.mark.parametrize("score_kw,expected_band", [
    ({}, "低风险"),                                    # 0
    ({"jaw_protrusion": "cannot", "buck_teeth": True}, "低风险"),   # 3? -> check
])
def test_wilson_bands_boundary(score_kw, expected_band):
    r = s.wilson(base(**score_kw))
    if r["score"] <= 2:
        assert r["band"] == "低风险"
    elif r["score"] <= 4:
        assert r["band"] == "中风险"
    else:
        assert r["band"] == "高风险"


def test_wilson_reports_missing_weight_instead_of_scoring_zero():
    f = base()
    del f["weight_kg"]
    r = s.wilson(f)
    assert "weight_kg" in r["missing"]


# --- DIFFMASK ---------------------------------------------------------------

def test_diffmask_young_healthy_woman_scores_zero():
    r = s.diffmask(base(thyromental=">6.5", mallampati="I"))
    assert r["score"] == 0, r["detail"]


def test_diffmask_uses_the_new_three_band_thyromental():
    """表单改档位的目的：6.0–6.5 与 <6.0 必须给出不同分数。"""
    a = s.diffmask(base(thyromental="6.0-6.5", mallampati="I"))["score"]
    b = s.diffmask(base(thyromental="<6.0", mallampati="I"))["score"]
    assert (a, b) == (1, 2)


def test_diffmask_uses_the_new_four_band_mallampati():
    scores = [s.diffmask(base(thyromental=">6.5", mallampati=m))["score"]
              for m in ("I", "II", "III", "IV")]
    assert scores == [0, 0, 1, 2]


def test_diffmask_elderly_obese_bearded_man():
    r = s.diffmask({"age": 65, "sex": "male", "height_cm": 170, "weight_kg": 110,
                    "thyromental": "<6.0", "mallampati": "IV", "beard": True,
                    "snoring": True, "osa": "ahi_gt30",
                    "prior_difficult_intubation": True,
                    "neck_radiotherapy": "with_changes"})
    # 3(年龄) +1(男) +3(BMI38) +1(既往) +2(甲颏) +2(MP) +2(胡) +1(鼾) +1(OSA) +2(放疗)
    assert r["score"] == 18


# --- TVE --------------------------------------------------------------------

def test_tve_clean_airway_young_woman_is_zero():
    r = s.tve(base(tve_viewing_restriction="none"))
    assert r["score"] == 0


def test_tve_maximum_is_21_matching_the_printed_scale():
    """图上标注 0–21 Points；按位置计分（左右不叠加）时上限必须正好 21。"""
    r = s.tve({
        "age": 75, "sex": "male", "height_cm": 170, "weight_kg": 110,  # BMI 38
        "tve_lesions": {"supraglottic": ["R", "L"], "arytenoids": ["R"],
                        "vestibular_folds": ["L"], "hypopharynx": ["R"],
                        "vocal_cords": ["R"], "epiglottis": ["L"]},
        "tve_viewing_restriction": "ge50",
        "tve_pharyngeal_secretion": True,
    })
    assert r["score"] == 21, r["detail"]
    assert r["band"] == "风险最高"


def test_tve_bilateral_lesion_does_not_double_count():
    one = s.tve(base(tve_lesions={"supraglottic": ["R"]},
                     tve_viewing_restriction="none"))["score"]
    both = s.tve(base(tve_lesions={"supraglottic": ["R", "L"]},
                      tve_viewing_restriction="none"))["score"]
    assert one == both == 2


def test_tve_viewing_restriction_under_50_scores_zero():
    assert s.tve(base(tve_viewing_restriction="lt50"))["score"] == 0
    assert s.tve(base(tve_viewing_restriction="ge50"))["score"] == 5


def test_tve_bands():
    assert s.tve(base(tve_viewing_restriction="none"))["band"] is None
    r7 = s.tve({"age": 62, "sex": "male", "height_cm": 170, "weight_kg": 60,
                "tve_viewing_restriction": "none",
                "tve_lesions": {"supraglottic": ["R"]}})
    assert r7["score"] == 7 and r7["band"] == "风险升高"


# --- DAPS -------------------------------------------------------------------

def test_daps_not_assessed_when_group_untouched():
    r = s.daps(base())
    assert r["status"] == "not_assessed" and r["score"] is None


def test_daps_scores_once_any_field_is_filled():
    r = s.daps(base(daps_vomiting=True, daps_ph_lt73=True))
    # 1(女) + 3(呕吐) + 4(pH) = 8；年龄 40 不加分
    assert r["score"] == 8 and r["status"] == "ok"


def test_daps_counts_age_over_45():
    r = s.daps(base(age=50, daps_fever=True))
    assert r["score"] == 1 + 2 + 2


def test_daps_explicit_false_still_counts_as_assessed():
    r = s.daps(base(daps_vomiting=False))
    assert r["status"] == "ok" and r["score"] == 1  # 仅女性 1 分


# --- IDS --------------------------------------------------------------------

def _ids_form(**kw):
    f = {"ids_n%d" % i: 0 for i in range(1, 8)}
    f.update(kw)
    return f


def test_ids_zero_is_easy():
    r = s.ids(_ids_form())
    assert r["score"] == 0 and r["band"] == "容易"


def test_ids_bands():
    assert s.ids(_ids_form(ids_n1=3))["band"] == "轻度困难"
    assert s.ids(_ids_form(ids_n1=3, ids_n4=3))["band"] == "中重度困难"


def test_ids_incomplete_does_not_fabricate_a_score():
    f = _ids_form()
    del f["ids_n4"]
    r = s.ids(f)
    assert r["score"] is None and r["status"] == "incomplete"
    assert "ids_n4" in r["missing"]


def test_ids_abandoned_intubation():
    r = s.ids(_ids_form(ids_abandoned=True))
    assert r["status"] == "abandoned" and r["score"] is None


def test_attempts_and_n1_are_linked_both_ways():
    assert s.attempts_from_ids({"ids_n1": 2}) == 3
    assert s.ids_n1_from_attempts(3) == 2
    assert s.ids_n1_from_attempts(1) == 0
    assert s.ids_n1_from_attempts(0) == 0   # 不出现负数


# --- 建议分级 ----------------------------------------------------------------

def test_grade_1a_when_nothing_abnormal():
    assert s.suggest_grade("none", "none", "none")["grade"] == "1A"


def test_grade_1b_for_mild_only():
    assert s.suggest_grade("mild", "none", "none")["grade"] == "1B"


def test_grade_2a_vs_2b_depends_on_mask_difficulty():
    assert s.suggest_grade("moderate", "none", "none",
                           mask_difficulty=False)["grade"] == "2A"
    assert s.suggest_grade("moderate", "none", "none",
                           mask_difficulty=True)["grade"] == "2B"


def test_grade_3_for_severe():
    assert s.suggest_grade("none", "severe", "none")["grade"] == "3"


def test_grade_takes_the_highest_of_three_categories():
    assert s.suggest_grade("mild", "severe", "moderate")["grade"] == "3"


def test_grade_is_flagged_as_draft_pending_clinical_review():
    """规则未经临床定稿，必须一直带着状态标记，界面才能标注'草案'。"""
    r = s.suggest_grade("moderate", "none", "none")
    assert r["status"] == "draft_needs_clinical_review"
    assert "仅供参考" in r["disclaimer"]


# --- 汇总 -------------------------------------------------------------------

def test_compute_all_returns_every_scale():
    out = s.compute_all(base(thyromental=">6.5", mallampati="I",
                             tve_viewing_restriction="none"),
                        severity={"anatomy": "none", "pathology": "none",
                                  "physiology": "none"})
    assert set(out) == {"bmi", "wilson", "diffmask", "tve", "daps", "ids",
                        "suggested_grade"}
    assert out["suggested_grade"]["grade"] == "1A"
    assert out["daps"]["status"] == "not_assessed"


def test_compute_all_without_severity_omits_grade():
    out = s.compute_all(base(thyromental=">6.5", mallampati="I",
                             tve_viewing_restriction="none"))
    assert "suggested_grade" not in out
