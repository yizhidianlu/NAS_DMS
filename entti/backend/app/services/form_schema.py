"""表单定义的加载、校验与展平。

表单 9.16 用 JSON 描述（form-schema/form_v9.16.json），这个模块负责三件事：

    validate(answers)          填写完整性与级联一致性校验
    flatten(answers)           勾选项 → 评分模块要的扁平字段
    severity_summary(answers)  勾选项 → 解剖/病理/生理三类的最高严重度

严重度标签直接写在每个选项上（细则 v0.5 的轻/中/重），聚合规则只有一条：
每一类取该类下所有已选项的最高严重度。改判定标准只需改 JSON，不动代码。
"""

import io
import json
import os
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "load_schema", "validate", "flatten", "severity_summary",
    "compute_case", "SEVERITY_RANK", "FormError",
]

SEVERITY_RANK = {"none": 0, "mild": 1, "moderate": 2, "severe": 3}
_RANK_TO_NAME = {0: "none", 1: "mild", 2: "moderate", 3: "severe"}

_DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "..", "form-schema", "form_v9.16.json",
)

_cache = {}


class FormError(ValueError):
    pass


def load_schema(path: Optional[str] = None) -> Dict[str, Any]:
    p = os.path.normpath(path or os.environ.get("ENTTI_FORM_SCHEMA") or _DEFAULT_PATH)
    key = (p, os.path.getmtime(p))
    if key not in _cache:
        _cache.clear()
        with io.open(p, encoding="utf-8") as fh:
            _cache[key] = json.load(fh)
    return _cache[key]


# --- 遍历 ------------------------------------------------------------------

def _groups(schema):
    """产出 (section, group_field)。"""
    for sec in schema["sections"]:
        for f in sec.get("fields", []):
            if f.get("type") == "checkbox_group":
                yield sec, f


def _option_fields(schema):
    """产出 (section, field)，field 是带 severity 选项的普通单选。"""
    for sec in schema["sections"]:
        for f in sec.get("fields", []):
            if f.get("type") == "radio" and any(
                    "severity" in o for o in f.get("options", [])):
                yield sec, f


def _grade_option(item, value):
    for o in (item.get("grades") or {}).get("options", []):
        if o["value"] == value:
            return o
    return None


def _selected_items(answers, group):
    """该组已勾选的 item 定义列表；gate 为假或缺失时返回空。"""
    if not answers.get(group["gate"]["key"]):
        return []
    picked = answers.get(group["key"]) or []
    if not isinstance(picked, (list, tuple)):
        picked = [picked]
    by_key = {it["key"]: it for it in group["items"]}
    return [by_key[k] for k in picked if k in by_key]


# --- 校验 ------------------------------------------------------------------

def field_labels(schema: Optional[Dict] = None) -> Dict[str, str]:
    """字段键 → 界面上的中文名。条件组的「有/无」开关与勾选项都用组名，
    程度选择用「勾选项名·程度」。缺项清单靠它把 age 显示成「年龄」。"""
    schema = schema or load_schema()
    labels: Dict[str, str] = {}
    for sec in schema["sections"]:
        for f in sec.get("fields", []):
            labels[f["key"]] = f.get("label") or f["key"]
            if f.get("type") == "checkbox_group":
                labels[f["gate"]["key"]] = f["gate"].get("label") or f.get("label") or f["key"]
                for item in f.get("items", []):
                    if item.get("grades"):
                        labels[item["grades"]["key"]] = "%s·程度" % item["label"]
    return labels


def validate(answers: Dict[str, Any], schema: Optional[Dict] = None) -> List[Dict[str, str]]:
    """返回错误列表（空列表表示通过）。不抛异常，便于界面逐项标红。"""
    schema = schema or load_schema()
    labels = field_labels(schema)
    errors: List[Dict[str, str]] = []

    def err(key, msg):
        errors.append({"field": key, "label": labels.get(key, key), "message": msg})

    for sec in schema["sections"]:
        if sec.get("readonly"):
            continue
        for f in sec.get("fields", []):
            key, ftype = f["key"], f.get("type")

            if ftype == "checkbox_group":
                gate = f["gate"]["key"]
                gate_val = answers.get(gate)
                picked = answers.get(key) or []
                if gate_val is None:
                    err(gate, "请选择「有」或「无」")
                elif gate_val is False and picked:
                    err(key, "已选择「无」，不应再有勾选项")
                elif gate_val is True and not picked:
                    err(key, "已选择「有」，请至少勾选一项")
                if f.get("single") and len(picked) > 1:
                    err(key, "该组只能选择一项")
                for item in _selected_items(answers, f):
                    if item.get("grades"):
                        gk = item["grades"]["key"]
                        if answers.get(gk) in (None, ""):
                            err(gk, "勾选「%s」后需选择程度" % item["label"])
                        elif _grade_option(item, answers.get(gk)) is None:
                            err(gk, "程度取值不在可选范围内")
                continue

            if f.get("required") and answers.get(key) in (None, "", []):
                err(key, "必填")
                continue

            val = answers.get(key)
            if val in (None, ""):
                continue
            if ftype == "number":
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    err(key, "应为数字")
                    continue
                if "min" in f and num < f["min"]:
                    err(key, "不应小于 %s" % f["min"])
                if "max" in f and num > f["max"]:
                    err(key, "不应大于 %s" % f["max"])
            elif ftype == "checkbox_multi":
                chosen = [val] if key == "tool" and isinstance(val, str) else val
                allowed = [o["value"] for o in f.get("options", [])]
                if not isinstance(chosen, list) or any(not isinstance(v, str) or v not in allowed for v in chosen):
                    err(key, "请选择有效的选项")
                elif len(set(chosen)) != len(chosen):
                    err(key, "选项不能重复")
            elif ftype == "radio":
                if val not in [o["value"] for o in f.get("options", [])]:
                    err(key, "取值不在可选范围内")
            elif ftype == "text" and f.get("pattern"):
                import re
                if not re.match(f["pattern"], str(val)):
                    err(key, "格式不正确")

    # 跨字段：总尝试次数与 IDS N1 必须自洽
    att, n1 = answers.get("attempts"), answers.get("ids_n1")
    if att not in (None, "") and n1 not in (None, "") and int(att) != int(n1) + 1:
        errors.append({"field": "attempts", "label": labels.get("attempts", "attempts"),
                       "message": "总尝试次数应等于 N1 + 1（当前 N1=%s）" % n1})
    return errors


# --- 展平 ------------------------------------------------------------------

_PASSTHROUGH_TYPES = {"text", "number", "date", "radio", "checkbox",
                      "checkbox_multi", "side_matrix"}


def flatten(answers: Dict[str, Any], schema: Optional[Dict] = None) -> Dict[str, Any]:
    """勾选项 → 评分模块的扁平输入。

    普通字段原样带过；勾选项按其 `emit` 写入；带程度的项按所选程度的 `emit` 写入。
    未勾选的项**不写入任何键**——评分模块据此区分「未选」与「填了 0」。
    """
    schema = schema or load_schema()
    flat: Dict[str, Any] = {}

    for sec in schema["sections"]:
        for f in sec.get("fields", []):
            if f.get("type") in _PASSTHROUGH_TYPES and f["key"] in answers:
                flat[f["key"]] = answers[f["key"]]

    for _, group in _groups(schema):
        for item in _selected_items(answers, group):
            if item.get("emit"):
                flat.update(item["emit"])
            if item.get("grades"):
                opt = _grade_option(item, answers.get(item["grades"]["key"]))
                if opt and opt.get("emit"):
                    flat.update(opt["emit"])
    return flat


# --- 严重度聚合 -------------------------------------------------------------

def severity_summary(answers: Dict[str, Any],
                     schema: Optional[Dict] = None) -> Dict[str, str]:
    """三类异常各取最高严重度，返回 {'anatomy':'moderate', ...}。"""
    schema = schema or load_schema()
    top = {"anatomy": 0, "pathology": 0, "physiology": 0}

    for sec, f in _option_fields(schema):
        cat = sec.get("category")
        if cat not in top:
            continue
        val = answers.get(f["key"])
        for o in f["options"]:
            if o["value"] == val:
                top[cat] = max(top[cat], SEVERITY_RANK.get(o.get("severity", "none"), 0))

    for sec, group in _groups(schema):
        cat = sec.get("category")
        if cat not in top:
            continue
        for item in _selected_items(answers, group):
            if item.get("grades"):
                opt = _grade_option(item, answers.get(item["grades"]["key"]))
                sev = opt.get("severity") if opt else None
            else:
                sev = item.get("severity")
            top[cat] = max(top[cat], SEVERITY_RANK.get(sev or "none", 0))

    return dict((k, _RANK_TO_NAME[v]) for k, v in top.items())


def severity_detail(answers: Dict[str, Any],
                    schema: Optional[Dict] = None) -> Dict[str, List[Dict[str, str]]]:
    """逐项列出每一类下的已选异常及其严重度，供界面展开核对。"""
    schema = schema or load_schema()
    out: Dict[str, List[Dict[str, str]]] = {"anatomy": [], "pathology": [], "physiology": []}

    for sec, f in _option_fields(schema):
        cat = sec.get("category")
        if cat not in out:
            continue
        val = answers.get(f["key"])
        for o in f["options"]:
            if o["value"] == val and o.get("severity", "none") != "none":
                out[cat].append({"label": "%s：%s" % (f["label"], o["label"]),
                                 "severity": o["severity"]})

    for sec, group in _groups(schema):
        cat = sec.get("category")
        if cat not in out:
            continue
        for item in _selected_items(answers, group):
            if item.get("grades"):
                opt = _grade_option(item, answers.get(item["grades"]["key"]))
                if opt and opt.get("severity"):
                    out[cat].append({"label": opt["label"],
                                     "severity": opt["severity"]})
            elif item.get("severity", "none") != "none":
                out[cat].append({"label": item["label"], "severity": item["severity"]})
    return out


# --- 一次算完 ---------------------------------------------------------------

def compute_case(answers: Dict[str, Any],
                 schema: Optional[Dict] = None) -> Dict[str, Any]:
    """校验 + 展平 + 评分 + 建议分级，API 保存病例时调用这一个函数。"""
    from . import scoring

    schema = schema or load_schema()
    errors = validate(answers, schema)
    flat = flatten(answers, schema)
    sev = severity_summary(answers, schema)
    pending = []
    for _, group in _groups(schema):
        for item in _selected_items(answers, group):
            grades = item.get("grades") or {}
            if grades.get("pending_severity"):
                option = _grade_option(item, answers.get(grades["key"]))
                if not option or "severity" not in option:
                    pending.append(item["label"])
    scores = scoring.compute_all(flat, severity=None if pending else sev)
    if pending:
        scores["suggested_grade"] = {
            "status": "pending",
            "reason": "、".join(pending) + "的遮挡程度已用于记录，建议分级规则待确认",
        }
    return {
        "form_version": schema["version"],
        "errors": errors,
        "severity": sev,
        "severity_detail": severity_detail(answers, schema),
        "scores": scores,
    }
