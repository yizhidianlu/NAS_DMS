"""Search the answers and scores as saved, using the same field definitions as the form."""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Float, and_, case, cast, func, select

from ..models import Case
from .form_schema import load_schema


class Criterion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str
    op: str
    value: Any = None


class SearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filters: list[Criterion] = Field(max_length=128)


@dataclass
class SearchField:
    key: str
    label: str
    type: str
    value: Any   # SQL expression; collections must be encoded as JSON
    options: tuple = ()
    unit: str | None = None
    applies: Any = None

    def public(self):
        out = {"key": self.key, "label": self.label, "type": self.type}
        if self.options:
            out["options"] = [{"value": v, "label": label} for v, label in self.options]
        if self.unit:
            out["unit"] = self.unit
        return out


def _options(options):
    return tuple((o["value"], o["label"] + ("（历史选项）" if o.get("legacy") else ""))
                 for o in options)


def _json(column, key):
    return func.json_extract(column, "$." + key)


def _collection(key):
    # json_quote preserves JSON arrays while also making a legacy scalar tool a
    # valid source for json_each. An explicitly cleared answer wins over its index.
    value = func.json_quote(_json(Case.form_json, key))
    fallback = {"tool": func.json_quote(Case.tool), "special_notes": Case.special_notes}
    if key in fallback:
        return case((func.json_type(Case.form_json, "$." + key).is_(None), fallback[key]),
                    else_=value)
    return value


def _has_items(collection, values=None, require_all=False):
    items = func.json_each(collection).table_valued("value", "type")
    where = items.c.type == "text"
    if values is not None:
        where = and_(where, items.c.value.in_(values))
    else:
        where = and_(where, items.c.value != "")
    if require_all and len(set(values)) > 1:
        count = select(func.count(items.c.value.distinct())).select_from(items).where(where)
        return count.correlate(Case).scalar_subquery() == len(set(values))
    return select(1).select_from(items).where(where).correlate(Case).exists()


def has_tool(tool):
    return _has_items(_collection("tool"), [tool])


def _number(value):
    # Old forms also accepted numeric strings. CASE guards json_type against bad
    # draft input so a non-number is never silently cast to zero by SQLite.
    numeric_json = case((func.json_valid(value) == 1, value), else_="null")
    return case((func.json_type(numeric_json).in_(("integer", "real")), cast(value, Float)))


def _with_index(column, path, fallback):
    return case((func.json_type(column, "$." + path).is_(None), fallback),
                else_=_json(column, path))


_SCORE_STATUSES = {
    "ok": "已评分", "not_assessed": "未评估", "incomplete": "未完成", "abandoned": "放弃插管",
}


def _computed(f):
    compute, key, label = f["compute"], f["key"], f["label"]
    if compute == "bmi":
        yield SearchField(key, label, "number", _json(Case.scores_json, compute))
    elif compute == "suggested_grade":
        status = _json(Case.scores_json, "suggested_grade.status")
        grade = _with_index(Case.scores_json, "suggested_grade.grade", Case.suggested_grade)
        yield SearchField(key, label, "choice", case((status == "pending", "pending"), else_=grade),
                          tuple((v, v) for v in ("1A", "1B", "2A", "2B", "3")) + (("pending", "待评估"),))
    else:
        path = compute + ".score"
        value = (_with_index(Case.scores_json, path, Case.ids_score) if compute == "ids"
                 else _json(Case.scores_json, path))
        yield SearchField(key, label, "number", value)
        statuses = {"ids": ("ok", "incomplete", "abandoned"),
                    "daps": ("ok", "not_assessed")}.get(compute)
        if statuses:
            yield SearchField(key + ".status", label + " · 评估状态", "choice",
                              _json(Case.scores_json, compute + ".status"),
                              tuple((s, _SCORE_STATUSES[s]) for s in statuses))


def _fields(f):
    key, label, kind = f["key"], f["label"], f["type"]
    if kind == "checkbox_group":
        gate = f["gate"]
        gate_value = _json(Case.form_json, gate["key"])
        yield SearchField(gate["key"], gate["label"] + " · 有无", "choice",
                          gate_value, _options(gate["options"]))
        applies = gate_value == 1
        items = _collection(key)
        yield SearchField(key, label, "multi", items, tuple((i["key"], i["label"]) for i in f["items"]),
                          applies=applies)
        for item in f["items"]:
            grades = item.get("grades")
            if grades:
                yield SearchField(grades["key"], item["label"] + " · " + grades["label"], "choice",
                                  _json(Case.form_json, grades["key"]), _options(grades["options"]),
                                  applies=and_(applies, _has_items(items, [item["key"]])))
    elif kind == "side_matrix":
        for row in f["rows"]:
            path = key + "." + row["key"]
            yield SearchField(path, label + " · " + row["label"], "multi",
                              _collection(path), _options(f["sides"]))
    elif kind == "computed":
        yield from _computed(f)
    elif kind == "checkbox_multi":
        yield SearchField(key, label, "multi", _collection(key), _options(f["options"]))
    else:
        value = _json(Case.form_json, key)
        if key in ("name", "name_pinyin", "hospital_id", "surgery_date"):
            value = getattr(Case, key)   # Registration may correct these after form entry.
        elif key in ("attempts", "subjective_grade"):
            value = _with_index(Case.form_json, key, getattr(Case, key))
        if kind == "number":
            yield SearchField(key, label, "number", _number(value), unit=f.get("unit"))
        elif kind == "checkbox":
            yield SearchField(key, label, "choice", value, ((True, "是"), (False, "否")))
        elif kind == "radio":
            yield SearchField(key, label, "choice", value, _options(f["options"]))
        elif kind in ("date", "text"):
            yield SearchField(key, label, kind, value)
        else:
            raise ValueError("未知的表单字段类型：" + kind)


def _sections():
    for section in load_schema()["sections"]:
        yield section, [field for definition in section["fields"] for field in _fields(definition)]


def catalog():
    return {"sections": [{"id": sec["id"], "title": sec["title"],
                          "fields": [f.public() for f in fields]} for sec, fields in _sections()]}


def _bound(field, value):
    if field.type == "date":
        if not isinstance(value, str):
            raise ValueError("日期请使用 YYYY-MM-DD 格式")
        try:
            iso = dt.date.fromisoformat(value).isoformat()
            if iso == value:
                return iso
        except ValueError:
            pass
        raise ValueError("日期请使用 YYYY-MM-DD 格式")
    if type(value) in (float, int):
        try:
            if math.isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise ValueError("请输入有效的数字")


def _predicate(field, op, value):
    if op in ("present", "missing") and value is None:
        if field.type == "multi":
            present = _has_items(field.value)
        else:
            present = field.value.is_not(None)
            if field.type in ("text", "choice"):
                present = and_(present, func.length(func.trim(field.value)) > 0)
        return present if op == "present" else ~present
    if field.type == "text" and op == "contains" and isinstance(value, str) and value.strip():
        return field.value.contains(value.strip(), autoescape=True)
    if field.type in ("number", "date") and op == "range" and isinstance(value, dict):
        if not value or set(value) - {"min", "max"}:
            raise ValueError("请至少指定一个范围边界")
        bounds = {k: _bound(field, v) for k, v in value.items()}
        if len(bounds) == 2 and bounds["min"] > bounds["max"]:
            raise ValueError("下限不能大于上限")
        parts = []
        if "min" in bounds:
            parts.append(field.value >= bounds["min"])
        if "max" in bounds:
            parts.append(field.value <= bounds["max"])
        return and_(*parts)
    options = {(type(v), v) for v, _ in field.options}

    def allowed(v):
        return type(v) in (str, bool, int, float) and (type(v), v) in options

    if field.type == "choice" and op == "eq" and allowed(value):
        return field.value == value
    if (field.type == "multi" and op in ("any", "all") and isinstance(value, list)
            and 0 < len(value) <= len(options) and all(allowed(v) for v in value)):
        return _has_items(field.value, value, require_all=op == "all")
    raise ValueError("筛选方式或取值无效")


def conditions(criteria):
    fields = {f.key: f for _, group in _sections() for f in group}
    for condition in criteria:
        field = fields.get(condition.field)
        if field is None:
            raise ValueError("未知的检索字段")
        try:
            predicate = _predicate(field, condition.op, condition.value)
        except ValueError as exc:
            raise ValueError(f"{field.label}：{exc}") from exc
        yield and_(field.applies, predicate) if field.applies is not None else predicate
