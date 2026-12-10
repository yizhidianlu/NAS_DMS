"""气道评估自动评分。

实现表单 9.16 第五部分与《术前气道评估细则 v0.5》中的量表：

    BMI / Wilson / DIFFMASK / TVE / DAPS   —— 术前预测
    IDS                                     —— 术后客观评价
    建议分级 (1A/1B/2A/2B/3)                —— 细则 v0.5，草案，待临床定稿

所有函数都是纯函数：输入一个扁平的表单答案 dict，输出
{score, band, detail, status}。detail 逐项列出得分来源，供界面展开核对，
也让"为什么是这个分"可追溯——监管审评要的就是这个。

约定：
  * 字段缺失 → 该项不计分，并记入 missing，而不是当 0 分处理。
  * 整份量表所需字段全缺 → status="not_assessed"，score=None。
"""

from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "compute_bmi", "wilson", "diffmask", "tve", "daps", "ids",
    "suggest_grade", "compute_all", "GRADING_RULES_STATUS",
]

_Detail = List[Dict[str, Any]]


def _d(detail: _Detail, label: str, points: int) -> None:
    if points:
        detail.append({"item": label, "points": points})


def _num(value) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


# --- BMI --------------------------------------------------------------------

def compute_bmi(form: Dict[str, Any]) -> Optional[float]:
    h, w = _num(form.get("height_cm")), _num(form.get("weight_kg"))
    if not h or not w or h <= 0:
        return None
    return round(w / ((h / 100.0) ** 2), 1)


# --- Wilson 评分（预测插管困难，本文档版满分 8） --------------------------------------

def wilson(form: Dict[str, Any]) -> Dict[str, Any]:
    """※ 本实现严格照抄表单 9.16 / 细则 v0.5 给出的分值，满分 **8** 分。

    经典 Wilson 量表 5 项各 0–2 分、满分 10 分；院方文档把"头颈活动度"和
    "牙齿特征"简化成了 0–1 分，故满分为 8。风险分界（0–2 低 / 3–4 中 / ≥5 高）
    沿用文档原值，不受影响。此处以院方文档为准，差异已报备。
    """
    detail: _Detail = []
    missing: List[str] = []
    total = 0

    w = _num(form.get("weight_kg"))
    if w is None:
        missing.append("weight_kg")
    else:
        pts = 0 if w <= 90 else (1 if w <= 110 else 2)
        _d(detail, "体重 %.1fkg" % w, pts)
        total += pts

    if form.get("head_neck_rom_le80"):
        _d(detail, "头颈活动度 <80°", 1)
        total += 1

    jaw = form.get("jaw_protrusion")
    pts = {"aligned": 1, "cannot": 2}.get(jaw, 0)
    if pts:
        _d(detail, {"aligned": "颌前伸时下门牙与上门牙平齐",
                    "cannot": "下颌无法前伸"}[jaw], pts)
        total += pts

    retr = form.get("mandible_retrusion")
    pts = {"mild": 1, "severe": 2}.get(retr, 0)
    if pts:
        _d(detail, {"mild": "轻度下颌退缩", "severe": "严重下颌退缩"}[retr], pts)
        total += pts

    if form.get("buck_teeth"):
        _d(detail, "上门牙突出明显（龅牙）", 1)
        total += 1

    band = "低风险" if total <= 2 else ("中风险" if total <= 4 else "高风险")
    return {"score": total, "band": band, "detail": detail, "missing": missing,
            "status": "ok", "max": 8}


# --- DIFFMASK 评分（预测面罩通气困难） --------------------------------------

def diffmask(form: Dict[str, Any]) -> Dict[str, Any]:
    detail: _Detail = []
    missing: List[str] = []
    total = 0

    age = _num(form.get("age"))
    if age is None:
        missing.append("age")
    else:
        pts = 0 if age < 45 else (2 if age < 60 else 3)
        _d(detail, "年龄 %d" % int(age), pts)
        total += pts

    sex = form.get("sex")
    if not sex:
        missing.append("sex")
    elif sex == "male":
        _d(detail, "男性", 1)
        total += 1

    bmi = compute_bmi(form)
    if bmi is None:
        missing.append("bmi")
    else:
        pts = 0 if bmi < 25 else (2 if bmi <= 35 else 3)
        _d(detail, "BMI %.1f" % bmi, pts)
        total += pts

    if form.get("prior_difficult_intubation"):
        _d(detail, "既往气管插管困难", 1)
        total += 1

    tm = form.get("thyromental")          # '>6.5' | '6.0-6.5' | '<6.0'
    if not tm:
        missing.append("thyromental")
    else:
        pts = {"6.0-6.5": 1, "<6.0": 2}.get(tm, 0)
        _d(detail, "甲颏距离 %s cm" % tm, pts)
        total += pts

    mp = form.get("mallampati")            # 'I' | 'II' | 'III' | 'IV'
    if not mp:
        missing.append("mallampati")
    else:
        pts = {"III": 1, "IV": 2}.get(mp, 0)
        _d(detail, "改良 Mallampati %s 级" % mp, pts)
        total += pts

    if form.get("beard"):
        _d(detail, "络腮胡", 2)
        total += 2
    if form.get("snoring"):
        _d(detail, "鼾症", 1)
        total += 1
    if form.get("osa") in ("ahi_5_30", "ahi_gt30", "suspected"):
        _d(detail, "睡眠呼吸暂停", 1)
        total += 1
    if form.get("neck_radiotherapy") == "with_changes":
        _d(detail, "颈部放疗引起改变", 2)
        total += 2

    return {"score": total, "band": None, "detail": detail, "missing": missing,
            "status": "ok", "max": 18}


# --- TVE 评分（预测困难气道管理，0–21） -------------------------------------
#
# 来源：表单 9.16 / 细则 v0.5 内嵌的 TVE 图表。
# 病变位置按位置计分，左右侧只作标记不叠加——这样上限恰为 21 分，
# 与图中标注的 "0–21 Points" 吻合。※ 该口径待临床确认，见方案 §10.3。

_TVE_LOCATION_POINTS = {
    "hypopharynx": 0,       # 下咽
    "supraglottic": 2,      # 声门上区
    "arytenoids": 1,        # 杓状软骨
    "vocal_cords": 0,       # 声带
    "vestibular_folds": 1,  # 室带
    "epiglottis": 0,        # 会厌
}
_TVE_LOCATION_LABELS = {
    "hypopharynx": "下咽", "supraglottic": "声门上区", "arytenoids": "杓状软骨",
    "vocal_cords": "声带", "vestibular_folds": "室带", "epiglottis": "会厌",
}


def tve(form: Dict[str, Any]) -> Dict[str, Any]:
    detail: _Detail = []
    missing: List[str] = []
    total = 0

    lesions = form.get("tve_lesions") or {}   # {location: ['R'] / ['L'] / ['R','L']}
    for loc, pts in _TVE_LOCATION_POINTS.items():
        sides = lesions.get(loc)
        if sides:
            label = "%s 病变（%s）" % (_TVE_LOCATION_LABELS[loc],
                                       "+".join(sorted(sides)) or "未标侧")
            _d(detail, label, pts)
            total += pts

    vr = form.get("tve_viewing_restriction")   # 'none' | 'lt50' | 'ge50'
    if not vr:
        missing.append("tve_viewing_restriction")
    elif vr == "ge50":
        _d(detail, "病变致视野遮挡 ≥50%", 5)
        total += 5

    if form.get("tve_pharyngeal_secretion"):
        _d(detail, "咽部分泌物潴留", 4)
        total += 4

    age = _num(form.get("age"))
    if age is None:
        missing.append("age")
    else:
        pts = 0 if age < 50 else (2 if age < 60 else (4 if age < 70 else 6))
        _d(detail, "年龄 %d" % int(age), pts)
        total += pts

    bmi = compute_bmi(form)
    if bmi is None:
        missing.append("bmi")
    elif bmi >= 35:
        _d(detail, "BMI ≥35", 1)
        total += 1

    if form.get("sex") == "male":
        _d(detail, "男性", 1)
        total += 1

    band = None
    if total >= 9:
        band = "风险最高"
    elif total >= 7:
        band = "风险升高"
    return {"score": total, "band": band, "detail": detail, "missing": missing,
            "status": "ok", "max": 21}


# --- DAPS 评分（预测生理性困难气道） ----------------------------------------
#
# 表单 9.16 原本未采集这些字段，已新增为默认折叠的选填分组。
# 整组一项未填 → 不出分（"未评估"），而不是算作 0 分。

_DAPS_ITEMS: List[Tuple[str, str, int]] = [
    ("daps_shift_change", "气管插管处于早晚交班", 2),
    ("daps_hypotension", "低血压", 2),
    ("daps_dyspnea", "呼吸困难", 2),
    ("daps_vomiting", "呕吐", 3),
    ("daps_shock_index_ge09", "休克指数 ≥0.9", 2),
    ("daps_ph_lt73", "pH <7.3", 4),
    ("daps_fever", "发热", 2),
    ("daps_unstable", "病情不稳定", 2),
    ("daps_gcs_lt15", "GCS <15 分", 2),
    ("daps_anxiety", "焦虑", 1),
]


def daps(form: Dict[str, Any]) -> Dict[str, Any]:
    if not any(k in form and form[k] is not None for k, _, _ in _DAPS_ITEMS):
        return {"score": None, "band": None, "detail": [], "missing": [],
                "status": "not_assessed", "max": 24}

    detail: _Detail = []
    total = 0

    if form.get("sex") == "female":
        _d(detail, "女性", 1)
        total += 1
    age = _num(form.get("age"))
    if age is not None and age > 45:
        _d(detail, "年龄 >45 岁", 2)
        total += 2

    for key, label, pts in _DAPS_ITEMS:
        if form.get(key):
            _d(detail, label, pts)
            total += pts

    return {"score": total, "band": None, "detail": detail, "missing": [],
            "status": "ok", "max": 24}


# --- IDS（插管后客观评价） --------------------------------------------------

_IDS_LABELS = {
    "n1": "额外尝试次数", "n2": "额外操作者人数", "n3": "替代技术次数",
    "n4": "声门暴露（Cormack 分级−1）", "n5": "提拉力增大",
    "n6": "需舌根按压", "n7": "声带内收",
}


def ids(form: Dict[str, Any]) -> Dict[str, Any]:
    if form.get("ids_abandoned"):
        return {"score": None, "band": "插管失败（放弃）", "detail": [],
                "missing": [], "status": "abandoned", "max": None}

    detail: _Detail = []
    missing: List[str] = []
    total = 0
    for key in ("n1", "n2", "n3", "n4", "n5", "n6", "n7"):
        v = form.get("ids_" + key)
        if v is None or v == "":
            missing.append("ids_" + key)
            continue
        pts = int(v)
        _d(detail, _IDS_LABELS[key], pts)
        total += pts

    if missing:
        return {"score": None, "band": None, "detail": detail,
                "missing": missing, "status": "incomplete", "max": None}

    if total == 0:
        band = "容易"
    elif total <= 5:
        band = "轻度困难"
    else:
        band = "中重度困难"
    return {"score": total, "band": band, "detail": detail, "missing": [],
            "status": "ok", "max": None}


def attempts_from_ids(form: Dict[str, Any]) -> Optional[int]:
    """总尝试次数 = N1 + 1。表单里两者联动，填一个自动算另一个。"""
    n1 = form.get("ids_n1")
    return None if n1 is None or n1 == "" else int(n1) + 1


def ids_n1_from_attempts(attempts) -> Optional[int]:
    a = _num(attempts)
    return None if a is None else max(0, int(a) - 1)


# --- 建议分级（细则 v0.5） ---------------------------------------------------
#
# ⚠ 细则 v0.5 用临床判断而非可计算的阈值来定义 1A/1B/2A/2B/3，本表是按细则
# 文字整理出的**保守草案**，必须由临床定稿后才能对外显示为"建议"。
# 在定稿前，界面上一律标注"草案·仅供参考"。见方案 §10.3。

GRADING_RULES_STATUS = "draft_needs_clinical_review"

_SEVERITY_ORDER = {None: 0, "none": 0, "mild": 1, "moderate": 2, "severe": 3}
_SEVERITY_LABEL = {0: "无", 1: "轻", 2: "中", 3: "重"}


def suggest_grade(anatomy: Optional[str], pathology: Optional[str],
                  physiology: Optional[str],
                  mask_difficulty: bool = False) -> Dict[str, Any]:
    """按三类异常的最高严重度给出建议分级。

    anatomy / pathology / physiology 取值 'none'|'mild'|'moderate'|'severe'，
    由表单选项上的 severity 标签聚合而来（见 form_v9.16.json）。
    """
    a = _SEVERITY_ORDER.get(anatomy, 0)
    p = _SEVERITY_ORDER.get(pathology, 0)
    ph = _SEVERITY_ORDER.get(physiology, 0)
    top = max(a, p, ph)

    if top == 0:
        grade, reason = "1A", "本评估流程完全无异常"
    elif top == 1:
        grade, reason = "1B", "仅存在轻度异常，对气道管理影响极低"
    elif top == 2:
        grade = "2B" if mask_difficulty else "2A"
        reason = ("存在中度异常" +
                  ("，且提示面罩通气困难" if mask_difficulty else "，无面罩通气困难指征"))
    else:
        grade, reason = "3", "存在重度异常，诱导后建立气道风险高"

    return {
        "grade": grade,
        "reason": reason,
        "severity": {
            "anatomy": _SEVERITY_LABEL[a],
            "pathology": _SEVERITY_LABEL[p],
            "physiology": _SEVERITY_LABEL[ph],
        },
        "status": GRADING_RULES_STATUS,
        "disclaimer": "草案规则，仅供参考，最终分级以临床医师判断为准",
    }


# --- 汇总 -------------------------------------------------------------------

def compute_all(form: Dict[str, Any],
                severity: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """一次算完所有量表。severity 由 form_schema 聚合得到，缺省则不出建议分级。"""
    out = {
        "bmi": compute_bmi(form),
        "wilson": wilson(form),
        "diffmask": diffmask(form),
        "tve": tve(form),
        "daps": daps(form),
        "ids": ids(form),
    }
    if severity is not None:
        out["suggested_grade"] = suggest_grade(
            severity.get("anatomy"), severity.get("pathology"),
            severity.get("physiology"),
            mask_difficulty=(out["diffmask"]["score"] or 0) >= 8,
        )
    return out
