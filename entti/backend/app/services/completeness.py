"""缺项漏项判定。

v0.1.6 起取消了审核流程（提交 → 审核 → 归档），改为随时核对数据是否齐全。
一例病例「齐全」必须同时满足：有住院号、至少一段视频、表单必填项全部填写且格式正确。
另有一种更严重的「漏」：术前登记了、却一直没建档——那一台手术的数据整个没采。

只统计手术日期在今天及以前的：明天的手术还没做，没有视频、没填表都是正常的。
"""

from __future__ import annotations

from typing import Any, Dict, List

from ..models import Case
from . import form_schema

# 这些在建档时就写进了病例本身，表单里存不存都以病例上的为准
_IDENTITY = ("name", "name_pinyin", "hospital_id", "surgery_date",
             "surgery_name", "room", "second_line", "first_line", "anesthesiologist")


def case_answers(case: Case) -> Dict[str, Any]:
    """与病例页加载时的合并规则一致：表单答案 + 病例上的身份信息（病例上的优先）。"""
    answers: Dict[str, Any] = dict(case.form_json or {})
    for key in _IDENTITY:
        val = getattr(case, key)
        if key == "surgery_date" and val is not None:
            val = val.isoformat()
        if val not in (None, ""):
            answers[key] = val
    return answers


def _form_started(case: Case) -> bool:
    return any(v not in (None, "", [])
               for k, v in (case.form_json or {}).items() if k not in _IDENTITY)


def case_issues(case: Case) -> List[Dict[str, Any]]:
    """这一例缺什么。空列表 = 齐全。"""
    issues: List[Dict[str, Any]] = []
    if not (case.hospital_id or "").strip():
        issues.append({"code": "no_hospital_id", "label": "缺住院号"})
    if not any(not v.is_image for v in case.videos):
        issues.append({"code": "no_video", "label": "缺视频"})
    if not _form_started(case):
        issues.append({"code": "form_empty", "label": "表单未填写"})
    else:
        seen, fields = set(), []
        for e in form_schema.validate(case_answers(case)):
            if e["field"] == "hospital_id" or e["label"] in seen:
                continue            # 住院号单独成一类，不在表单缺项里重复
            seen.add(e["label"])
            fields.append(e["label"] if e["message"] == "必填"
                          else "%s（%s）" % (e["label"], e["message"]))
        if fields:
            issues.append({"code": "form_incomplete",
                           "label": "表单缺 %d 项" % len(fields), "fields": fields})
    return issues
