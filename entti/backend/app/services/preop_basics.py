"""Conservative conversion of optional scheduling data to existing form answers."""
import math
import re

from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


class PreopBasics(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, strict=True)
    age: float | None = Field(default=None, ge=0, le=120)
    sex: Literal['male', 'female'] | None = None
    height_cm: float | None = Field(default=None, ge=50, le=250)
    weight_kg: float | None = Field(default=None, ge=2, le=300)
    diagnosis: str | None = Field(default=None, max_length=4096)


def basics_dict(value):
    return PreopBasics.model_validate(value or {}).model_dump(exclude_none=True)


def parse_basics(values, notes):
    result = {}
    labels = dict(age='年龄', sex='性别', height_cm='身高', weight_kg='体重', diagnosis='诊断')
    units = dict(age=r'(?:岁|年)?', height_cm=r'(?:cm|厘米)?', weight_kg=r'(?:kg|千克|公斤)?')
    limits = dict(age=(0,120), height_cm=(50,250), weight_kg=(2,300))
    for key, value in values.items():
        text = str(value).strip() if value is not None else ''
        if text.lower() in ('', '-', '--', '—', '/', '无', '未知', '不详', 'nan', 'null', 'none'):
            continue
        if key == 'diagnosis':
            parsed = text if len(text) <= 4096 else None
        elif key == 'sex':
            parsed = {'男':'male', '女':'female', 'male':'male', 'female':'female', 'm':'male', 'f':'female'}.get(text.lower())
        else:
            match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*' + units[key], text, re.I)
            parsed = float(match[1]) if match else None
            low, high = limits[key]
            if parsed is not None and (not math.isfinite(parsed) or not low <= parsed <= high):
                parsed = None
        if parsed is None:
            notes.append('%s「%s」无法直接带入，请在表单中核对填写' % (labels[key], text[:80]))
        else:
            result[key] = parsed
    return result


def seed_case(case, prefill):
    """Only absent keys are eligible; saved values and deliberate blanks win."""
    from .form_schema import compute_case
    answers = dict(case.form_json or {})
    additions = {k:v for k,v in basics_dict(prefill).items() if k not in answers}
    if not additions:
        return
    answers.update(additions)
    result = compute_case(answers)
    case.form_json = answers
    case.form_version = result['form_version']
    case.scores_json = result['scores']
    case.severity_json = dict(summary=result['severity'], detail=result['severity_detail'])
    case.ids_score = (result['scores'].get('ids') or {}).get('score')
    case.suggested_grade = (result['scores'].get('suggested_grade') or {}).get('grade')
